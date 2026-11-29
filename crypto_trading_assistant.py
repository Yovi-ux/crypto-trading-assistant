"""
Crypto Trading Assistant - Python 3 / Pydroid 3
Features:
- Telegram inline-button dashboard
- Trade journal with SL, TP, strategy, risk %, reasons, fees and net PnL
- Chart screenshot storage (Telegram file_id)
- Income/expense tracker
- Daily routine checklist
- Reminders (works while this script is running)
- Weekly PDF performance report with dark trading theme
- Rule-based mistake checks (not an AI model)

Install:
    pip install pyTelegramBotAPI reportlab

Run:
    1. Put your BotFather token in BOT_TOKEN below.
    2. Run: python main.py
    3. Open your bot and send /start

Security:
- Keep your bot token private.
- This bot does not connect to an exchange or place trades.
- Back up trading_assistant.db regularly.
"""

import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from functools import wraps

import telebot
from telebot import types

# ---------- CONFIG ----------
BOT_TOKEN = "9148094992:AAEHBgFDZOcly2ZaN3l0dYMshf9HLzgHZzs"
CURRENCY = "USDT"
DB_FILE = "trading_assistant.db"
POLLING_TIMEOUT = 30

if not BOT_TOKEN or BOT_TOKEN == "PASTE_BOTFATHER_TOKEN_HERE":
    raise SystemExit("Please add your BotFather token to BOT_TOKEN in main.py")

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
db = sqlite3.connect(DB_FILE, check_same_thread=False)
db.row_factory = sqlite3.Row
lock = threading.RLock()

# ---------- DATABASE ----------
def init_db():
    with lock:
        cur = db.cursor()
        cur.executescript("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            entry REAL NOT NULL,
            exit_price REAL,
            quantity REAL NOT NULL,
            stop_loss REAL,
            take_profit REAL,
            risk_pct REAL,
            strategy TEXT,
            entry_reason TEXT,
            exit_reason TEXT,
            gross_pnl REAL,
            fees REAL DEFAULT 0,
            net_pnl REAL,
            status TEXT DEFAULT 'CLOSED',
            screenshot_file_id TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS money (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            amount REAL NOT NULL,
            category TEXT,
            note TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS routines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            task TEXT NOT NULL,
            day TEXT NOT NULL,
            done INTEGER DEFAULT 0,
            UNIQUE(user_id, task, day)
        );
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            remind_at TEXT NOT NULL,
            sent INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS screenshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            file_id TEXT NOT NULL,
            caption TEXT,
            created_at TEXT NOT NULL
        );
        """)
        db.commit()

def query(sql, params=(), one=False):
    with lock:
        cur = db.execute(sql, params)
        rows = cur.fetchall()
        db.commit()
    return (rows[0] if rows else None) if one else rows

def now():
    return datetime.now()

def today():
    return now().strftime("%Y-%m-%d")

def money(x):
    return f"{float(x or 0):,.2f} {CURRENCY}"

# ---------- UI ----------
def main_keyboard():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("📒 Trading Journal", callback_data="journal"),
        types.InlineKeyboardButton("📊 Performance", callback_data="performance"),
        types.InlineKeyboardButton("🧠 Mistake Check", callback_data="mistakes"),
        types.InlineKeyboardButton("💰 Money Tracker", callback_data="money"),
        types.InlineKeyboardButton("🗓 Daily Routine", callback_data="routine"),
        types.InlineKeyboardButton("⏰ Reminders", callback_data="reminders"),
        types.InlineKeyboardButton("🏆 Weekly Certificate", callback_data="certificate"),
        types.InlineKeyboardButton("📸 Chart Upload", callback_data="chart"),
        types.InlineKeyboardButton("❓ Help", callback_data="help"),
    )
    return kb

def send_home(chat_id, text="🤖 <b>CRYPTO TRADING ASSISTANT</b>\nChoose an option:"):
    bot.send_message(chat_id, text, reply_markup=main_keyboard())

def back_keyboard():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ Main menu", callback_data="home"))
    return kb

def user_only(func):
    @wraps(func)
    def wrapper(message, *args, **kwargs):
        return func(message, *args, **kwargs)
    return wrapper

# Simple in-memory conversation state; restart clears pending prompts.
user_state = {}

def ask_trade(message):
    user_state[message.from_user.id] = {"step": "trade"}
    bot.send_message(
        message.chat.id,
        "Send trade details in ONE message using this format:\n\n"
        "<code>BTCUSDT LONG 65000 67000 0.01 64000 68000 1.5 Breakout "
        "Support bounce Target reached</code>\n\n"
        "Order: SYMBOL SIDE ENTRY EXIT QTY SL TP RISK% STRATEGY ENTRY_REASON EXIT_REASON\n"
        "Use 0 for unknown SL/TP/risk. Exit price is required for a closed trade."
    )

def ask_money(message, kind):
    user_state[message.from_user.id] = {"step": kind}
    bot.send_message(
        message.chat.id,
        f"Send {kind} details:\n<code>25 Food Lunch</code>\nFormat: AMOUNT CATEGORY NOTE"
    )

def ask_reminder(message):
    user_state[message.from_user.id] = {"step": "reminder"}
    bot.send_message(
        message.chat.id,
        "Send reminder like:\n<code>2026-12-01 09:30 Review BTC setup</code>\n"
        "Use local phone date/time (YYYY-MM-DD HH:MM text)."
    )

def ask_routine(message):
    user_state[message.from_user.id] = {"step": "routine"}
    bot.send_message(
        message.chat.id,
        "Send one routine task to add for today, e.g.:\n<code>Review trading plan</code>"
    )

# ---------- REPORTS / ANALYSIS ----------
def performance_text(user_id, days=None):
    if days:
        since = (now() - timedelta(days=days)).isoformat(timespec="seconds")
        rows = query("SELECT * FROM trades WHERE user_id=? AND status='CLOSED' AND created_at>=?",
                     (user_id, since))
    else:
        rows = query("SELECT * FROM trades WHERE user_id=? AND status='CLOSED'", (user_id,))
    count = len(rows)
    wins = sum(1 for r in rows if (r["net_pnl"] or 0) > 0)
    losses = sum(1 for r in rows if (r["net_pnl"] or 0) < 0)
    net = sum((r["net_pnl"] or 0) for r in rows)
    gross = sum((r["gross_pnl"] or 0) for r in rows)
    fees = sum((r["fees"] or 0) for r in rows)
    winrate = wins / count * 100 if count else 0
    return (f"📊 <b>{'LAST 7 DAYS' if days else 'ALL-TIME'} PERFORMANCE</b>\n\n"
            f"Trades: <b>{count}</b>\nWins: {wins} | Losses: {losses}\n"
            f"Win rate: <b>{winrate:.1f}%</b>\n"
            f"Gross PnL: {money(gross)}\nFees: {money(fees)}\n"
            f"Net PnL: <b>{money(net)}</b>")

def mistake_text(user_id):
    since = (now() - timedelta(days=30)).isoformat(timespec="seconds")
    rows = query("SELECT * FROM trades WHERE user_id=? AND status='CLOSED' AND created_at>=? ORDER BY id",
                 (user_id, since))
    if not rows:
        return "🧠 <b>MISTAKE CHECK</b>\n\nAdd some closed trades first. I need journal data to review."
    flags = []
    high_risk = [r for r in rows if (r["risk_pct"] or 0) > 2]
    missing_sl = [r for r in rows if not r["stop_loss"]]
    no_reason = [r for r in rows if not (r["entry_reason"] or "").strip()]
    losses = [r for r in rows if (r["net_pnl"] or 0) < 0]
    if high_risk:
        flags.append(f"⚠️ {len(high_risk)} trade(s) had risk above 2%. Review position sizing.")
    if missing_sl:
        flags.append(f"⚠️ {len(missing_sl)} trade(s) had no stop-loss recorded.")
    if no_reason:
        flags.append(f"⚠️ {len(no_reason)} trade(s) had no entry reason recorded.")
    if len(losses) >= 3:
        flags.append(f"⚠️ {len(losses)} losing trades in the last 30 days. Review whether the same setup or condition repeats.")
    if not flags:
        flags.append("✅ No obvious journal-rule flags found in the last 30 days.")
    flags.append("\nThis is rule-based journal feedback, not AI or financial advice. It cannot know whether a trade was objectively good.")
    return "🧠 <b>MISTAKE CHECK — LAST 30 DAYS</b>\n\n" + "\n".join(flags)

def money_text(user_id):
    rows = query("SELECT kind, amount FROM money WHERE user_id=?", (user_id,))
    income = sum(r["amount"] for r in rows if r["kind"] == "INCOME")
    expense = sum(r["amount"] for r in rows if r["kind"] == "EXPENSE")
    return (f"💰 <b>MONEY TRACKER</b>\n\nIncome: {money(income)}\n"
            f"Expenses: {money(expense)}\nNet cash flow: <b>{money(income-expense)}</b>\n\n"
            "Note: This is a personal cash-flow tracker, separate from exchange account balance.")

def journal_text(user_id):
    rows = query("SELECT * FROM trades WHERE user_id=? ORDER BY id DESC LIMIT 8", (user_id,))
    if not rows:
        return "📒 No trades saved yet. Use /addtrade to add your first trade."
    text = "📒 <b>RECENT TRADES</b>\n\n"
    for r in rows:
        pnl = r["net_pnl"] if r["net_pnl"] is not None else 0
        text += (f"#{r['id']} <b>{r['symbol']} {r['side']}</b> — {r['status']}\n"
                 f"Entry {r['entry']} | Exit {r['exit_price']}\n"
                 f"Net PnL: {money(pnl)}\n"
                 f"Strategy: {r['strategy'] or '-'}\n\n")
    return text

# ---------- PDF CERTIFICATE ----------
def make_certificate(user_id):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib import colors

    start = (now() - timedelta(days=7)).isoformat(timespec="seconds")
    rows = query("SELECT * FROM trades WHERE user_id=? AND status='CLOSED' AND created_at>=?",
                 (user_id, start))
    total = len(rows)
    wins = sum(1 for r in rows if (r["net_pnl"] or 0) > 0)
    net = sum((r["net_pnl"] or 0) for r in rows)
    fees = sum((r["fees"] or 0) for r in rows)
    winrate = wins / total * 100 if total else 0
    avg_risk = sum((r["risk_pct"] or 0) for r in rows) / total if total else 0

    # Transparent, descriptive score; not a prediction or trading recommendation.
    discipline = 100
    if any((r["risk_pct"] or 0) > 2 for r in rows): discipline -= 20
    if any(not r["stop_loss"] for r in rows): discipline -= 15
    if any(not (r["entry_reason"] or "").strip() for r in rows): discipline -= 10
    discipline = max(0, discipline)
    grade = "A" if discipline >= 90 else "B" if discipline >= 75 else "C" if discipline >= 60 else "D"

    filename = f"weekly_certificate_{user_id}.pdf"
    c = canvas.Canvas(filename, pagesize=A4)
    w, h = A4
    c.setFillColor(colors.HexColor("#0B1020"))
    c.rect(0, 0, w, h, fill=1, stroke=0)
    c.setStrokeColor(colors.HexColor("#20D6C7"))
    c.setLineWidth(3)
    c.roundRect(28, 28, w-56, h-56, 18, fill=0, stroke=1)
    c.setFillColor(colors.HexColor("#20D6C7"))
    c.setFont("Helvetica-Bold", 24)
    c.drawCentredString(w/2, h-105, "TRADING PERFORMANCE")
    c.setFillColor(colors.white)
    c.setFont("Helvetica", 14)
    c.drawCentredString(w/2, h-135, "WEEKLY CRYPTO JOURNAL CERTIFICATE")
    c.setFillColor(colors.HexColor("#AAB6D3"))
    c.setFont("Helvetica", 10)
    c.drawCentredString(w/2, h-165, f"Period ending {now().strftime('%d %B %Y')}")
    c.setFillColor(colors.HexColor("#20D6C7"))
    c.setFont("Helvetica-Bold", 48)
    c.drawCentredString(w/2, h-255, grade)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(w/2, h-280, f"JOURNAL DISCIPLINE GRADE: {grade}")
    metrics = [
        ("Closed trades", str(total)),
        ("Win rate", f"{winrate:.1f}%"),
        ("Net PnL", f"{net:.2f} {CURRENCY}"),
        ("Fees recorded", f"{fees:.2f} {CURRENCY}"),
        ("Average recorded risk", f"{avg_risk:.2f}%"),
        ("Journal discipline score", f"{discipline}/100"),
    ]
    y = h-345
    for label, value in metrics:
        c.setFillColor(colors.HexColor("#17233D"))
        c.roundRect(65, y-10, w-130, 38, 8, fill=1, stroke=0)
        c.setFillColor(colors.HexColor("#AAB6D3"))
        c.setFont("Helvetica", 11)
        c.drawString(82, y+4, label)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 12)
        c.drawRightString(w-82, y+4, value)
        y -= 52
    c.setFillColor(colors.HexColor("#AAB6D3"))
    c.setFont("Helvetica", 8)
    c.drawCentredString(w/2, 55, "Based only on journal data entered by the user. Not a guarantee of future results.")
    c.save()
    return filename

# ---------- REMINDER WORKER ----------
def reminder_worker():
    while True:
        try:
            current = now().isoformat(timespec="minutes")
            due = query("SELECT * FROM reminders WHERE sent=0 AND remind_at<=?", (current,))
            for r in due:
                try:
                    bot.send_message(r["user_id"], "⏰ <b>REMINDER</b>\n\n" + r["text"])
                    query("UPDATE reminders SET sent=1 WHERE id=?", (r["id"],))
                except Exception:
                    pass
        except Exception as e:
            print("Reminder worker error:", e)
        time.sleep(20)

threading.Thread(target=reminder_worker, daemon=True).start()

# ---------- COMMANDS ----------
@bot.message_handler(commands=["start", "menu"])
def start(message):
    send_home(message.chat.id)

@bot.message_handler(commands=["help"])
def help_cmd(message):
    bot.send_message(
        message.chat.id,
        "<b>COMMANDS</b>\n"
        "/addtrade — add closed trade\n"
        "/trades — recent journal\n"
        "/performance — all-time stats\n"
        "/mistakes — rule-based mistake check\n"
        "/income — add income\n"
        "/expense — add expense\n"
        "/money — money report\n"
        "/addroutine — add today's routine task\n"
        "/routine — today's routine\n"
        "/remind — add reminder\n"
        "/myreminders — upcoming reminders\n"
        "/weekly — last 7 days stats\n"
        "/certificate — create dark PDF certificate"
    )

@bot.message_handler(commands=["addtrade"])
def addtrade(message):
    ask_trade(message)

@bot.message_handler(commands=["trades"])
def trades(message):
    bot.send_message(message.chat.id, journal_text(message.from_user.id), reply_markup=back_keyboard())

@bot.message_handler(commands=["performance"])
def performance(message):
    bot.send_message(message.chat.id, performance_text(message.from_user.id), reply_markup=back_keyboard())

@bot.message_handler(commands=["weekly"])
def weekly(message):
    bot.send_message(message.chat.id, performance_text(message.from_user.id, 7), reply_markup=back_keyboard())

@bot.message_handler(commands=["mistakes"])
def mistakes(message):
    bot.send_message(message.chat.id, mistake_text(message.from_user.id), reply_markup=back_keyboard())

@bot.message_handler(commands=["income"])
def income(message):
    ask_money(message, "income")

@bot.message_handler(commands=["expense"])
def expense(message):
    ask_money(message, "expense")

@bot.message_handler(commands=["money"])
def money_report(message):
    bot.send_message(message.chat.id, money_text(message.from_user.id), reply_markup=back_keyboard())

@bot.message_handler(commands=["addroutine"])
def addroutine(message):
    ask_routine(message)

@bot.message_handler(commands=["routine"])
def routine(message):
    rows = query("SELECT * FROM routines WHERE user_id=? AND day=?", (message.from_user.id, today()))
    if not rows:
        bot.send_message(message.chat.id, "No tasks for today. Use /addroutine to add one.", reply_markup=back_keyboard())
        return
    kb = types.InlineKeyboardMarkup()
    for r in rows:
        mark = "✅" if r["done"] else "⬜"
        kb.add(types.InlineKeyboardButton(f"{mark} {r['task']}", callback_data=f"r_done:{r['id']}"))
    kb.add(types.InlineKeyboardButton("⬅️ Main menu", callback_data="home"))
    bot.send_message(message.chat.id, "🗓 <b>TODAY'S ROUTINE</b>\nTap a task to toggle completion:", reply_markup=kb)

@bot.message_handler(commands=["remind"])
def remind(message):
    ask_reminder(message)

@bot.message_handler(commands=["myreminders"])
def myreminders(message):
    rows = query("SELECT * FROM reminders WHERE user_id=? AND sent=0 ORDER BY remind_at LIMIT 10",
                 (message.from_user.id,))
    if not rows:
        bot.send_message(message.chat.id, "No upcoming reminders.", reply_markup=back_keyboard())
        return
    text = "⏰ <b>UPCOMING REMINDERS</b>\n\n"
    for r in rows:
        text += f"#{r['id']} {r['remind_at']} — {r['text']}\n"
    bot.send_message(message.chat.id, text, reply_markup=back_keyboard())

@bot.message_handler(commands=["certificate"])
def certificate(message):
    try:
        filename = make_certificate(message.from_user.id)
        with open(filename, "rb") as f:
            bot.send_document(message.chat.id, f, caption="🏆 Your weekly trading journal certificate")
        os.remove(filename)
    except Exception as e:
        bot.send_message(message.chat.id, f"Certificate error: {e}")

# ---------- BUTTON HANDLERS ----------
@bot.callback_query_handler(func=lambda call: True)
def callbacks(call):
    uid, chat_id, data = call.from_user.id, call.message.chat.id, call.data
    try:
        if data == "home":
            bot.answer_callback_query(call.id)
            send_home(chat_id)
        elif data == "journal":
            bot.answer_callback_query(call.id)
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("➕ Add trade", callback_data="add_trade"))
            kb.add(types.InlineKeyboardButton("📜 Recent trades", callback_data="show_trades"))
            kb.add(types.InlineKeyboardButton("⬅️ Main menu", callback_data="home"))
            bot.send_message(chat_id, "📒 <b>TRADING JOURNAL</b>", reply_markup=kb)
        elif data == "add_trade":
            bot.answer_callback_query(call.id)
            user_state[uid] = {"step": "trade"}
            bot.send_message(chat_id,
                "Send trade details in ONE message:\n"
                "<code>BTCUSDT LONG 65000 67000 0.01 64000 68000 1.5 Breakout SupportBounce TargetReached</code>\n"
                "Order: SYMBOL SIDE ENTRY EXIT QTY SL TP RISK% STRATEGY ENTRY_REASON EXIT_REASON. "
                "Use 0 for unknown optional values.")
        elif data == "show_trades":
            bot.answer_callback_query(call.id)
            bot.send_message(chat_id, journal_text(uid), reply_markup=back_keyboard())
        elif data == "performance":
            bot.answer_callback_query(call.id)
            bot.send_message(chat_id, performance_text(uid), reply_markup=back_keyboard())
        elif data == "mistakes":
            bot.answer_callback_query(call.id)
            bot.send_message(chat_id, mistake_text(uid), reply_markup=back_keyboard())
        elif data == "money":
            bot.answer_callback_query(call.id)
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("➕ Add income", callback_data="add_income"),
                   types.InlineKeyboardButton("➖ Add expense", callback_data="add_expense"))
            kb.add(types.InlineKeyboardButton("💰 View money report", callback_data="show_money"))
            kb.add(types.InlineKeyboardButton("⬅️ Main menu", callback_data="home"))
            bot.send_message(chat_id, "💰 <b>MONEY TRACKER</b>", reply_markup=kb)
        elif data == "add_income":
            bot.answer_callback_query(call.id)
            user_state[uid] = {"step": "income"}
            bot.send_message(chat_id, "Send income: <code>100 Freelance Payment</code> (AMOUNT CATEGORY NOTE)")
        elif data == "add_expense":
            bot.answer_callback_query(call.id)
            user_state[uid] = {"step": "expense"}
            bot.send_message(chat_id, "Send expense: <code>25 Food Lunch</code> (AMOUNT CATEGORY NOTE)")
        elif data == "show_money":
            bot.answer_callback_query(call.id)
            bot.send_message(chat_id, money_text(uid), reply_markup=back_keyboard())
        elif data == "routine":
            bot.answer_callback_query(call.id)
            rows = query("SELECT * FROM routines WHERE user_id=? AND day=?", (uid, today()))
            if not rows:
                bot.send_message(chat_id, "No tasks today. Use /addroutine to add one.")
            else:
                kb = types.InlineKeyboardMarkup()
                for r in rows:
                    mark = "✅" if r["done"] else "⬜"
                    kb.add(types.InlineKeyboardButton(f"{mark} {r['task']}", callback_data=f"r_done:{r['id']}"))
                kb.add(types.InlineKeyboardButton("⬅️ Main menu", callback_data="home"))
                bot.send_message(chat_id, "Tap a task to toggle it:", reply_markup=kb)
        elif data.startswith("r_done:"):
            rid = int(data.split(":")[1])
            row = query("SELECT * FROM routines WHERE id=? AND user_id=?", (rid, uid), one=True)
            if row:
                query("UPDATE routines SET done=? WHERE id=?", (0 if row["done"] else 1, rid))
            bot.answer_callback_query(call.id, "Routine updated")
            bot.send_message(chat_id, "Routine updated. Use /routine to refresh.")
        elif data == "reminders":
            bot.answer_callback_query(call.id)
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("➕ Add reminder", callback_data="add_reminder"))
            kb.add(types.InlineKeyboardButton("📋 My reminders", callback_data="list_reminders"))
            kb.add(types.InlineKeyboardButton("⬅️ Main menu", callback_data="home"))
            bot.send_message(chat_id, "⏰ <b>REMINDERS</b>", reply_markup=kb)
        elif data == "add_reminder":
            bot.answer_callback_query(call.id)
            user_state[uid] = {"step": "reminder"}
            bot.send_message(chat_id, "Send reminder: <code>2026-12-01 09:30 Review BTC setup</code> (YYYY-MM-DD HH:MM TEXT)")
        elif data == "list_reminders":
            bot.answer_callback_query(call.id)
            rows = query("SELECT * FROM reminders WHERE user_id=? AND sent=0 ORDER BY remind_at LIMIT 10", (uid,))
            text = "⏰ <b>UPCOMING REMINDERS</b>\n\n" + "\n".join(
                f"#{r['id']} {r['remind_at']} — {r['text']}" for r in rows
            ) if rows else "No upcoming reminders."
            bot.send_message(chat_id, text, reply_markup=back_keyboard())
        elif data == "certificate":
            bot.answer_callback_query(call.id)
            filename = make_certificate(uid)
            with open(filename, "rb") as f:
                bot.send_document(chat_id, f, caption="🏆 Dark Trading Theme — Weekly Certificate")
            os.remove(filename)
        elif data == "chart":
            bot.answer_callback_query(call.id)
            bot.send_message(chat_id, "📸 Send a chart screenshot with an optional caption. I will save it in your journal.")
        elif data == "help":
            bot.answer_callback_query(call.id)
            help_cmd(call.message)
        else:
            bot.answer_callback_query(call.id, "Unknown option")
    except Exception as e:
        bot.answer_callback_query(call.id, "Something went wrong")
        print("Callback error:", e)

# ---------- TEXT / PHOTO INPUT ----------
@bot.message_handler(content_types=["photo"])
def photo_handler(message):
    file_id = message.photo[-1].file_id
    caption = message.caption or ""
    query("INSERT INTO screenshots(user_id,file_id,caption,created_at) VALUES(?,?,?,?)",
          (message.from_user.id, file_id, caption, now().isoformat(timespec="seconds")))
    bot.reply_to(message, "📸 Screenshot saved. AI chart interpretation is a later integration; this version only stores the image reference.")

@bot.message_handler(content_types=["text"])
def text_handler(message):
    uid = message.from_user.id
    state = user_state.get(uid)
    if not state:
        bot.send_message(message.chat.id, "Use /start to open your dashboard.")
        return
    step = state["step"]
    try:
        if step == "trade":
            parts = message.text.split(maxsplit=10)
            if len(parts) < 5:
                raise ValueError("Not enough fields")
            # symbol side entry exit qty [sl] [tp] [risk] [strategy] [entry reason] [exit reason]
            symbol, side = parts[0].upper(), parts[1].upper()
            if side not in ("LONG", "SHORT"):
                raise ValueError("Side must be LONG or SHORT")
            entry, exit_price, qty = map(float, parts[2:5])
            sl = float(parts[5]) if len(parts) > 5 else 0
            tp = float(parts[6]) if len(parts) > 6 else 0
            risk = float(parts[7]) if len(parts) > 7 else 0
            strategy = parts[8] if len(parts) > 8 else ""
            entry_reason = parts[9] if len(parts) > 9 else ""
            exit_reason = parts[10] if len(parts) > 10 else ""
            if min(entry, exit_price, qty) <= 0 or min(sl, tp, risk) < 0:
                raise ValueError("Prices and quantity must be positive; optional fields cannot be negative")
            gross = ((exit_price-entry) if side == "LONG" else (entry-exit_price)) * qty
            fees = 0.0
            net = gross - fees
            query("""INSERT INTO trades
                (user_id,symbol,side,entry,exit_price,quantity,stop_loss,take_profit,risk_pct,
                 strategy,entry_reason,exit_reason,gross_pnl,fees,net_pnl,status,created_at)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (uid,symbol,side,entry,exit_price,qty,sl or None,tp or None,risk or None,
                  strategy,entry_reason,exit_reason,gross,fees,net,"CLOSED",now().isoformat(timespec="seconds")))
            user_state.pop(uid, None)
            bot.reply_to(message, f"✅ <b>Trade saved</b>\n{symbol} {side}\nGross/net PnL (before fees): {money(net)}\n"
                                  f"SL: {sl or 'Not set'} | TP: {tp or 'Not set'}\nRisk: {risk or 'Not recorded'}%")
        elif step in ("income", "expense"):
            p = message.text.split(maxsplit=2)
            if len(p) < 2:
                raise ValueError()
            amount = float(p[0])
            if amount <= 0:
                raise ValueError()
            category = p[1]
            note = p[2] if len(p) > 2 else ""
            kind = "INCOME" if step == "income" else "EXPENSE"
            query("INSERT INTO money(user_id,kind,amount,category,note,created_at) VALUES(?,?,?,?,?,?)",
                  (uid,kind,amount,category,note,now().isoformat(timespec="seconds")))
            user_state.pop(uid, None)
            bot.reply_to(message, f"✅ {kind} saved: {money(amount)} — {category}")
        elif step == "routine":
            task = message.text.strip()
            query("INSERT OR IGNORE INTO routines(user_id,task,day,done) VALUES(?,?,?,0)",
                  (uid,task,today()))
            user_state.pop(uid, None)
            bot.reply_to(message, f"🗓 Routine task added: {task}\nUse /routine to view and tick it.")
        elif step == "reminder":
            p = message.text.split(maxsplit=2)
            if len(p) < 3:
                raise ValueError()
            remind_at = datetime.strptime(p[0] + " " + p[1], "%Y-%m-%d %H:%M")
            if remind_at <= now():
                bot.reply_to(message, "Please choose a future date and time.")
                return
            text = p[2]
            query("INSERT INTO reminders(user_id,text,remind_at,sent) VALUES(?,?,?,0)",
                  (uid,text,remind_at.isoformat(timespec="minutes")))
            user_state.pop(uid, None)
            bot.reply_to(message, f"⏰ Reminder saved for {remind_at.strftime('%Y-%m-%d %H:%M')}.")
    except Exception:
        bot.reply_to(message, "❌ Format not understood. Please try again or send /start.")

# ---------- START ----------
init_db()
print("Crypto Trading Assistant is running...")
bot.infinity_polling(timeout=POLLING_TIMEOUT, long_polling_timeout=POLLING_TIMEOUT, skip_pending=True)
