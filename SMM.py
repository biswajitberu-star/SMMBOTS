import json, time, requests, asyncio
from io import BytesIO
import qrcode
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, filters
import threading

# ========= CONFIG =========
BOT_TOKEN = "8592841752:AAF7AVrqYoY5XGt0qS2PPzv36LZzVwSTg2g"
ADMIN_ID = 6669598781

API_URL = "https://easysmmpanel.com/api/v2"
API_KEY = "0fc692c1fd90f88ebf6064595b144ef6"

UPI_ID = "9932225612@ybl"
UPI_NAME = "SMM PANEL"

MIN_ORDER = 10
COOLDOWN = 20  # seconds
SERVICES_PER_PAGE = 10
CACHE_DURATION = 30

FOLLOWER_SERVICE_IDS = ["641","625","4828","4889","1697","4890"]

# ========= DATABASE =========
def load():
    try:
        return json.load(open("db.json"))
    except:
        return {}

def save(d):
    json.dump(d, open("db.json","w"), indent=2)

db = load()
pending = {}  # track user steps
cooldown = {}
buy_pages = {}

# ========= SERVICE CACHE =========
SERVICE_CACHE = {"time": 0, "data": {}}

def fetch_services_cached():
    now = time.time()
    if now - SERVICE_CACHE["time"] > CACHE_DURATION:
        try:
            r = requests.post(API_URL, data={"key": API_KEY, "action": "services"}).json()
            service_price = {}
            for s in r:
                sid = s["service"]
                name = s["name"]
                price = float(s.get("rate", 0))
                if price > 0:
                    service_price[str(sid)] = {
                        "name": name,
                        "price": price,
                        "min": int(s.get("min", 1)),
                        "max": int(s.get("max", 1000000))
                    }
            SERVICE_CACHE["data"] = service_price
            SERVICE_CACHE["time"] = now
        except Exception as e:
            print("❌ Failed to fetch services:", e)
    return SERVICE_CACHE["data"]

SERVICE_PRICE = fetch_services_cached()

async def refresh_services():
    global SERVICE_PRICE
    while True:
        SERVICE_PRICE = fetch_services_cached()
        await asyncio.sleep(CACHE_DURATION)

# ========= USER HELPERS =========
def user(uid):
    if uid not in db:
        db[uid] = {}
    db[uid].setdefault("balance", 0)
    db[uid].setdefault("orders", [])
    db[uid].setdefault("history", [])
    db[uid].setdefault("ref", None)
    db[uid].setdefault("ref_earn", 0)
    return db[uid]

def menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 Balance", callback_data="bal"),
         InlineKeyboardButton("📊 Stats", callback_data="stats")],
        [InlineKeyboardButton("🛒 Buy", callback_data="buy")],
        [InlineKeyboardButton("➕ Add Balance", callback_data="addbal")],
        [InlineKeyboardButton("📦 Orders", callback_data="orders"),
         InlineKeyboardButton("📜 History", callback_data="history")],
        [InlineKeyboardButton("🎁 Referral", callback_data="ref")],
        [InlineKeyboardButton("🔄 Refresh", callback_data="refresh")]
    ])

async def safe_edit(q, text, reply_markup=None):
    try:
        await q.edit_message_text(text, reply_markup=reply_markup)
    except Exception as e:
        if "Message is not modified" in str(e):
            await q.answer()
        else:
            raise e

async def ignore_bad_request(coro):
    try:
        await coro
    except:
        pass

# ========= QR GENERATOR =========
def generate_qr(amount):
    upi = f"upi://pay?pa={UPI_ID}&pn={UPI_NAME}&am={amount}&cu=INR"
    qr = qrcode.make(upi)
    bio = BytesIO()
    bio.name="qr.png"
    qr.save(bio)
    bio.seek(0)
    return bio

# ========= START =========
async def start(update: Update, ctx):
    uid = str(update.effective_user.id)
    u = user(uid)
    ref = ctx.args[0] if ctx.args else None
    if ref and ref in db and ref != uid:
        u["ref"] = ref
        db[ref]["balance"] += 1
        db[ref]["ref_earn"] += 1
        db[ref]["history"].append("✅ Earned ₹1 from referral")
    save(db)
    await update.message.reply_text("🔥 PRO SMM PANEL", reply_markup=menu())

# ========= BALANCE =========
async def bal(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    await q.answer()
    await safe_edit(q, f"💰 Balance: ₹{user(uid)['balance']}", reply_markup=menu())

# ========= STATS =========
async def stats(update, ctx):
    q = update.callback_query
    users = len(db)
    orders = sum(len(u["orders"]) for u in db.values())
    await safe_edit(q, f"📊 Stats\nUsers: {users}\nOrders: {orders}", reply_markup=menu())

# ========= ADD BALANCE =========
async def addbal(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    pending[uid] = {"step": "add_balance"}
    await ctx.bot.send_message(uid, "Enter amount you want to add (minimum ₹10):")
    await ignore_bad_request(q.answer())

# ========= BUY MENU =========
async def buy(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    buy_pages[uid] = 0
    await send_buy_page(uid, q, 0)
    await ignore_bad_request(q.answer())

async def send_buy_page(uid, q, page):
    global SERVICE_PRICE
    SERVICE_PRICE = fetch_services_cached()
    items = list(SERVICE_PRICE.items())
    start = page * SERVICES_PER_PAGE
    end = start + SERVICES_PER_PAGE
    kb = []
    for sid, data in items[start:end]:
        kb.append([InlineKeyboardButton(f"{data['name']}\n₹{data['price']}/1k | Min:{data['min']} Max:{data['max']}", callback_data=f"buy_{sid}")])
    nav = []
    if start > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data="prev_page"))
    if end < len(items):
        nav.append(InlineKeyboardButton("Next ➡️", callback_data="next_page"))
    if nav:
        kb.append(nav)
    kb.append([InlineKeyboardButton("🔙 Back", callback_data="menu")])
    await safe_edit(q, "Select service:", reply_markup=InlineKeyboardMarkup(kb))

async def navigate_page(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    page = buy_pages.get(uid, 0)
    if q.data == "next_page":
        page += 1
    elif q.data == "prev_page":
        page -= 1
    page = max(page, 0)
    buy_pages[uid] = page
    await send_buy_page(uid, q, page)

async def buy_service(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    await q.answer()
    service = q.data.replace("buy_","")
    SERVICE_PRICE = fetch_services_cached()
    if service not in SERVICE_PRICE:
        await q.answer("❌ Invalid service")
        return
    pending[uid] = {"step": "link", "service": service}
    await q.message.reply_text("🔗 Send the link you want to boost:")

async def back_menu(update, ctx):
    q = update.callback_query
    await safe_edit(q, "🔥 PRO SMM PANEL", reply_markup=menu())
    await ignore_bad_request(q.answer())

# ========= MESSAGE HANDLER =========
async def msg(update, ctx):
    uid = str(update.effective_user.id)
    text = update.message.text
    global SERVICE_PRICE
    SERVICE_PRICE = fetch_services_cached()

    if uid in cooldown and time.time() - cooldown[uid] < COOLDOWN:
        return await update.message.reply_text(f"⏳ Wait {COOLDOWN} sec between actions")
    if uid not in pending:
        return

    data = pending[uid]
    if not isinstance(data, dict) or "step" not in data:
        pending.pop(uid)
        return

    step = data["step"]

    # ====== ADD BALANCE WITH UPI + UTR ======
    if step == "add_balance":
        try:
            amt = int(text)
        except:
            return await update.message.reply_text("❌ Enter a valid number")
        if amt < 10:
            return await update.message.reply_text("❌ Minimum ₹10")
        # Move to UTR pending
        pending[uid] = {"step": "utr_pending", "amount": amt}
        qr = generate_qr(amt)
        await update.message.reply_photo(
            qr,
            caption=f"💳 Pay ₹{amt} using UPI\nUPI ID: {UPI_ID}\nAfter payment, send your UTR here."
        )
        return

    elif step == "utr_pending":
        utr = text.strip()
        amt = data["amount"]
        # Notify admin with buttons
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Approve", callback_data=f"ok_{uid}_{amt}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"no_{uid}")
            ]
        ])
        await ctx.bot.send_message(
            ADMIN_ID,
            f"💰 Payment request from user {uid}\nAmount: ₹{amt}\nUTR: {utr}",
            reply_markup=kb
        )
        await update.message.reply_text("✅ Payment submitted for admin approval. Wait for confirmation.")
        pending.pop(uid)
        return

    # ====== BUY FLOW ======
    if step == "link":
        data["link"] = text
        data["step"] = "qty"
        pending[uid] = data
        return await update.message.reply_text(f"Enter quantity (minimum {MIN_ORDER}):")

    if step == "qty":
        try:
            qty = int(text)
        except:
            return await update.message.reply_text("❌ Enter a valid number")
        if qty < MIN_ORDER:
            return await update.message.reply_text(f"❌ Minimum order {MIN_ORDER}")

        service = data["service"]
        if service in FOLLOWER_SERVICE_IDS and qty == 100:
            cost = 10
        else:
            cost = (qty / 1000) * SERVICE_PRICE[service]["price"]

        u = user(uid)
        if u["balance"] < cost:
            return await update.message.reply_text(f"❌ Low balance. Need ₹{cost}")

        data.update({"qty": qty, "cost": cost, "step": "confirm"})
        pending[uid] = data

        kb = [[
            InlineKeyboardButton("✅ Confirm", callback_data="confirm_buy"),
            InlineKeyboardButton("❌ Cancel", callback_data="cancel_buy")
        ]]
        return await update.message.reply_text(
            f"Confirm Order?\nQty: {qty}\nCost: ₹{cost}",
            reply_markup=InlineKeyboardMarkup(kb)
        )

# ========= CONFIRM ORDER =========
async def confirm_buy(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    data = pending.get(uid)
    if not data:
        return await safe_edit(q, "Session expired")

    if q.data == "confirm_buy":
        service = data["service"]
        link = data["link"].strip()

        # Clean Instagram links
        if "instagram.com" in link:
            link = link.split("?")[0].rstrip("/")
            link = link.replace("https://","").replace("http://","")
            link = link.replace("www.instagram.com/","").replace("instagram.com/","").split("/")[0]

        qty = data["qty"]
        cost = data["cost"]
        u = user(uid)
        if u["balance"] < cost:
            pending.pop(uid)
            return await safe_edit(q, f"❌ Low balance. Need ₹{cost}")

        u["balance"] -= cost
        u["history"].append(f"-₹{cost} Order placed")
        save(db)

        try:
            r = requests.post(API_URL, data={
                "key": API_KEY,
                "action": "add",
                "service": service,
                "link": link,
                "quantity": str(qty)
            }).json()
        except Exception as e:
            u["balance"] += cost
            u["history"].append(f"+₹{cost} Refund due to API error")
            save(db)
            pending.pop(uid)
            return await safe_edit(q, f"❌ API error: {e}")

        if isinstance(r, dict) and r.get("success"):
            u["orders"].append(r.get("order", "N/A"))
            save(db)
            cooldown[uid] = time.time()
            pending.pop(uid)
            await safe_edit(q, f"✅ Order placed!\nID: {r.get('order','N/A')}")
        else:
            u["balance"] += cost
            u["history"].append(f"+₹{cost} Refund due to API failure")
            save(db)
            pending.pop(uid)
            error_msg = r.get("error") if isinstance(r, dict) else str(r)
            await safe_edit(q, f"❌ Failed to place order:\n{error_msg}")

    elif q.data == "cancel_buy":
        pending.pop(uid)
        await safe_edit(q, "❌ Order cancelled")

# ========= ADMIN =========
async def admin(update, ctx):
    q = update.callback_query
    if q.from_user.id != ADMIN_ID:
        return
    data = q.data
    if data.startswith("ok_"):
        _, uid, amount = data.split("_")
        amount = int(amount)
        user(uid)["balance"] += amount
        user(uid)["history"].append(f"+₹{amount} deposit")
        save(db)
        await ctx.bot.send_message(uid, f"✅ ₹{amount} added to balance")
        await safe_edit(q, "Approved")
    elif data.startswith("no_"):
        _, uid = data.split("_")
        await ctx.bot.send_message(uid, "❌ Payment rejected")
        await safe_edit(q, "Rejected")

# ========= HISTORY =========
async def history(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    hist = user(uid)["history"][-20:] or ["No history yet"]
    await safe_edit(q, "\n".join(hist), reply_markup=menu())

# ========= ORDERS =========
async def orders(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    o = user(uid)["orders"][-10:] or ["No orders yet"]
    await safe_edit(q, "\n".join(map(str,o)), reply_markup=menu())

# ========= REFERRAL =========
async def referral(update, ctx):
    q = update.callback_query
    uid = str(q.from_user.id)
    link = f"https://t.me/{ctx.bot.username}?start={uid}"
    u = user(uid)
    await safe_edit(q, f"🎁 Referral Program\nYour link: {link}\nEarn ₹1 per referral\nTotal earned: ₹{u['ref_earn']}", reply_markup=menu())

# ========= REFRESH =========
async def refresh_menu(update, ctx):
    q = update.callback_query
    await q.answer("🔄 Refreshed services")
    await safe_edit(q, "🔥 PRO SMM PANEL", reply_markup=menu())

# ========= BACKGROUND LOOP =========
def start_background_loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(refresh_services())

# ========= MAIN =========
def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    # Commands
    app.add_handler(CommandHandler("start", start))

    # Callback handlers
    app.add_handler(CallbackQueryHandler(bal, pattern="^bal$"))
    app.add_handler(CallbackQueryHandler(stats, pattern="^stats$"))
    app.add_handler(CallbackQueryHandler(addbal, pattern="^addbal$"))
    app.add_handler(CallbackQueryHandler(history, pattern="^history$"))
    app.add_handler(CallbackQueryHandler(orders, pattern="^orders$"))
    app.add_handler(CallbackQueryHandler(referral, pattern="^ref$"))
    app.add_handler(CallbackQueryHandler(admin, pattern="^ok_|^no_"))
    app.add_handler(CallbackQueryHandler(buy, pattern="^buy$"))
    app.add_handler(CallbackQueryHandler(navigate_page, pattern="^next_page$|^prev_page$"))
    app.add_handler(CallbackQueryHandler(back_menu, pattern="^menu$"))
    app.add_handler(CallbackQueryHandler(buy_service, pattern="^buy_"))
    app.add_handler(CallbackQueryHandler(confirm_buy, pattern="^confirm_buy$|^cancel_buy$"))
    app.add_handler(CallbackQueryHandler(refresh_menu, pattern="^refresh$"))

    # Messages
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, msg))

    # Start background service refresh
    threading.Thread(target=start_background_loop, daemon=True).start()

    print("🚀 PRO SMM BOT RUNNING")
    app.run_polling()

if __name__ == "__main__":
    main()