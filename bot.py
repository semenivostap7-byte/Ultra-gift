# Сервер донатів ULTRA GIFT: pip install aiohttp
# Запуск: BOT_TOKEN=... python bot.py
import asyncio, hashlib, hmac, json, os, sqlite3, time
from urllib.parse import parse_qsl
from aiohttp import web, ClientSession

TOKEN = os.environ["BOT_TOKEN"]          # токен тільки тут, НІКОЛИ не в index.html
PORT = int(os.environ.get("PORT", 8080))
CODES = {"STARS", "ARDA", "PARTA", "ATLAS"}

db = sqlite3.connect(os.environ.get("DB", "data.db"))
db.execute("CREATE TABLE IF NOT EXISTS pay(id TEXT PRIMARY KEY, user INTEGER, stars INTEGER, claimed INTEGER DEFAULT 0)")
db.execute("CREATE TABLE IF NOT EXISTS promo(code TEXT, user INTEGER, UNIQUE(code,user))")

async def tg(method, **data):
    async with ClientSession() as s:
        async with s.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=data) as r:
            j = await r.json()
    if not j.get("ok"):
        raise RuntimeError(j)
    return j["result"]

def user_of(init_data):
    """Перевіряє, що запит справді прийшов з Telegram."""
    d = dict(parse_qsl(init_data))
    got = d.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    good = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, got) or time.time() - int(d.get("auth_date", 0)) > 86400:
        raise web.HTTPForbidden()
    return json.loads(d["user"])["id"]

async def body(req):
    b = json.loads(await req.text())
    return user_of(b.get("initData", "")), b

async def invoice(req):
    uid, b = await body(req)
    n = b.get("stars")
    if type(n) is not int or not 1 <= n <= 1000:
        raise web.HTTPBadRequest()
    link = await tg("createInvoiceLink", title="Ігрові зірки", description=f"{n} ігрових зірок",
                    payload=f"{uid}:{n}", currency="XTR", prices=[{"label": "Зірки", "amount": n}])
    return web.json_response({"link": link})

async def claim(req):
    uid, b = await body(req)
    with db:
        for pid in b.get("ack", []):
            db.execute("UPDATE pay SET claimed=1 WHERE id=? AND user=?", (str(pid), uid))
    rows = db.execute("SELECT id, stars FROM pay WHERE user=? AND claimed=0", (uid,)).fetchall()
    return web.json_response({"payments": [{"id": i, "stars": s} for i, s in rows]})

async def promo(req):
    uid, b = await body(req)
    code = b.get("code")
    if code not in CODES:
        return web.json_response({"ok": False})
    used = db.execute("SELECT COUNT(*) FROM promo WHERE code=?", (code,)).fetchone()[0]
    mine = db.execute("SELECT 1 FROM promo WHERE code=? AND user=?", (code, uid)).fetchone()
    if not mine and used >= 10:
        return web.json_response({"ok": False})
    with db:
        db.execute("INSERT OR IGNORE INTO promo VALUES(?,?)", (code, uid))
    return web.json_response({"ok": True})

async def handle(u):
    q = u.get("pre_checkout_query")
    if q:  # Telegram чекає відповідь до 10 секунд
        ok = q["currency"] == "XTR" and q["invoice_payload"] == f'{q["from"]["id"]}:{q["total_amount"]}'
        extra = {} if ok else {"error_message": "Створи рахунок ще раз"}
        await tg("answerPreCheckoutQuery", pre_checkout_query_id=q["id"], ok=ok, **extra)
        return
    m = u.get("message") or {}
    p = m.get("successful_payment")
    if p:
        with db:
            db.execute("INSERT OR IGNORE INTO pay(id,user,stars) VALUES(?,?,?)",
                       (p["telegram_payment_charge_id"], m["from"]["id"], p["total_amount"]))
    elif m.get("text", "").startswith("/paysupport"):
        await tg("sendMessage", chat_id=m["chat"]["id"],
                 text="Питання щодо оплати чи повернення: напиши @ТВІЙ_НІК і вкажи дату та суму.")

async def poll():
    offset = 0
    while True:
        try:
            for u in await tg("getUpdates", offset=offset, timeout=30,
                              allowed_updates=["message", "pre_checkout_query"]):
                await handle(u)
                offset = u["update_id"] + 1
        except Exception as e:
            print("помилка:", type(e).__name__)
            await asyncio.sleep(3)

@web.middleware
async def cors(req, handler):
    res = await handler(req)
    res.headers["Access-Control-Allow-Origin"] = "*"
    return res

async def main():
    app = web.Application(middlewares=[cors])
    app.add_routes([web.post("/invoice", invoice), web.post("/claim", claim), web.post("/promo", promo)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await poll()

asyncio.run(main())
