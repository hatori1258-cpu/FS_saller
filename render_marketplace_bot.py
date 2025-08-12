"""
Render-ready Telegram Marketplace Bot (Polling)
Filename: render_marketplace_bot.py

Features:
- /start with Buy & Sell and Buy Priority menu
- Categories: YouTube, Telegram, Instagram, Other
- Sell flow: seller posts title, description, link, price, optional image
- Listings saved in SQLite with a `priority` flag (0/1)
- Listings show "Contact Seller" button and "Buy Priority 🚀" button
  - Contact Seller opens seller chat via tg://user?id=...
  - Buy Priority button opens admin's Telegram (@ADMIN_USERNAME) so seller can message you to pay
- Admin commands:
  - /sendpriority <listing_id>  -> mark listing priority=1 (admin only)
  - /removepriority <listing_id> -> set priority=0
  - /listpending -> show pending listings (admin only)
- Sorting: priority listings appear first, then recent listings

Deployment notes for Render:
- Use polling (Application.run_polling()). On Render, create a service from this repo and run `python render_marketplace_bot.py`.
- Files included below: this Python file, requirements.txt, Procfile (for Render if you want a worker process).

Configuration (set these as environment variables on Render):
- BOT_TOKEN = <your bot token>
- ADMIN_ID = <your numeric telegram id>
- ADMIN_USERNAME = <your telegram username without @, e.g. Sharik_pathan>

How to deploy on Render (summary):
1. Push this code to a GitHub repo.
2. In Render dashboard, create a new "Service" -> "Web Service" or "Private Service" and connect your repo.
3. Set the start command to: `python render_marketplace_bot.py`
4. Add environment variables BOT_TOKEN, ADMIN_ID, ADMIN_USERNAME.
5. Deploy. The bot will run and keep polling.

IMPORTANT: Polling works but webhook is more efficient; for simplicity and quick deployment we use polling.

"""

import os
import logging
import sqlite3
from datetime import datetime
from functools import wraps
from typing import Optional

from telegram import (
    __version__ as TG_VER,
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
    ConversationHandler,
)

# ---------- Logging ----------
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------- Config from env ----------
BOT_TOKEN = os.environ.get('BOT_TOKEN')
ADMIN_ID = int(os.environ.get('ADMIN_ID', '0'))
ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'admin_username')  # without @
DATA_DIR = 'data'
DB_PATH = os.path.join(DATA_DIR, 'marketplace.db')
IMAGES_DIR = os.path.join(DATA_DIR, 'images')
os.makedirs(IMAGES_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

if not BOT_TOKEN or ADMIN_ID == 0:
    logger.warning('BOT_TOKEN or ADMIN_ID not set. Set environment variables before running.')

# ---------- DB Init ----------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('''
        CREATE TABLE IF NOT EXISTS listings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            seller_id INTEGER,
            seller_username TEXT,
            title TEXT,
            description TEXT,
            link TEXT,
            price REAL,
            category TEXT,
            image TEXT,
            status TEXT DEFAULT 'approved', -- use 'approved' by default; change if you want admin approval flow
            priority INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    conn.close()

init_db()

# ---------- Conversation states ----------
(CAT, TITLE, DESC, LINK, PRICE, IMAGE) = range(6)

# ---------- Helpers ----------
def admin_only(func):
    @wraps(func)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        user = update.effective_user
        if not user or user.id != ADMIN_ID:
            if update.callback_query:
                await update.callback_query.answer('Only admin can perform this.', show_alert=True)
            else:
                await update.effective_message.reply_text('Only admin can perform this command.')
            return
        return await func(update, context, *args, **kwargs)
    return wrapped

# ---------- Keyboards ----------
def main_keyboard():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add('Buy 🛒', 'Sell 📤')
    kb.add('Buy Priority 🚀')
    return kb

def categories_keyboard(one_time=True):
    kb = ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=one_time)
    kb.add('YouTube', 'Telegram')
    kb.add('Instagram', 'Other')
    kb.add('Back 🔙')
    return kb

def listing_inline_kb(listing_id: int, seller_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    # Contact seller button using tg://user?id=SELLER_ID
    kb.add(InlineKeyboardButton('Contact Seller 📩', url=f'tg://user?id={seller_id}'))
    # Buy Priority button opens admin's telegram to message
    kb.add(InlineKeyboardButton('Buy Priority 🚀', url=f'https://t.me/{ADMIN_USERNAME}'))
    return kb

# ---------- Command Handlers ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('Welcome to Marketplace Bot! Choose an option:', reply_markup=main_keyboard())

# ----- Sell flow -----
async def sell_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('Choose category:', reply_markup=categories_keyboard())
    return CAT

async def sell_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    if text == 'Back 🔙':
        await update.message.reply_text('Back to main.', reply_markup=main_keyboard())
        return ConversationHandler.END
    context.user_data['category'] = text
    await update.message.reply_text('Send item title:')
    return TITLE

async def sell_title(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['title'] = update.message.text
    await update.message.reply_text('Send description:')
    return DESC

async def sell_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['description'] = update.message.text
    await update.message.reply_text('Send link (product/channel/profile):')
    return LINK

async def sell_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['link'] = update.message.text
    await update.message.reply_text('Send price (number):')
    return PRICE

async def sell_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        price = float(update.message.text.strip())
    except Exception:
        await update.message.reply_text('Invalid price. Send a number like 5 or 5.50')
        return PRICE
    context.user_data['price'] = price
    await update.message.reply_text('Send an image (optional) or type /skip to continue.')
    return IMAGE

async def sell_skip_image(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = context.user_data
    seller = update.effective_user
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('''INSERT INTO listings (seller_id, seller_username, title, description, link, price, category, image, status, priority)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
               (seller.id, seller.username or '', data['title'], data['description'], data['link'], data['price'], data['category'], None, 'approved', 0))
    listing_id = cur.lastrowid
    conn.commit()
    conn.close()
    await update.message.reply_text(f'Listing submitted and is live! Listing ID: {listing_id}', reply_markup=main_keyboard())
    context.user_data.clear()
    return ConversationHandler.END

async def sell_image(update: Update, context: ContextTypes.DEFAULT_TYPE):
    photo = update.message.photo[-1]
    file = await photo.get_file()
    filename = f"img_{int(datetime.utcnow().timestamp())}_{photo.file_id}.jpg"
    path = os.path.join(IMAGES_DIR, filename)
    await file.download_to_drive(path)
    data = context.user_data
    seller = update.effective_user
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('''INSERT INTO listings (seller_id, seller_username, title, description, link, price, category, image, status, priority)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
               (seller.id, seller.username or '', data['title'], data['description'], data['link'], data['price'], data['category'], filename, 'approved', 0))
    listing_id = cur.lastrowid
    conn.commit()
    conn.close()
    await update.message.reply_text(f'Listing with image submitted and is live! Listing ID: {listing_id}', reply_markup=main_keyboard())
    context.user_data.clear()
    return ConversationHandler.END

async def sell_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('Sell cancelled.', reply_markup=main_keyboard())
    context.user_data.clear()
    return ConversationHandler.END

# ----- Buy flow -----
async def buy_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('Choose category to browse:', reply_markup=categories_keyboard())
    return CAT

async def browse_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.text == 'Back 🔙':
        await update.message.reply_text('Back to main.', reply_markup=main_keyboard())
        return ConversationHandler.END
    category = update.message.text
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('''SELECT id, title, price, seller_id, seller_username, image, priority FROM listings
                   WHERE status=? AND category=? ORDER BY priority DESC, created_at DESC''', ('approved', category))
    rows = cur.fetchall()
    conn.close()
    if not rows:
        await update.message.reply_text('No listings in this category yet.')
        return ConversationHandler.END
    for row in rows:
        lid, title, price, seller_id, seller_username, image, priority = row
        txt = f"*{title}*\nPrice: {price}\nSeller: @{seller_username if seller_username else 'tg_user'}\nID: {lid}"
        kb = listing_inline_kb(lid, seller_id)
        if image:
            try:
                await update.message.reply_photo(photo=open(os.path.join(IMAGES_DIR, image), 'rb'), caption=txt, parse_mode='Markdown', reply_markup=kb)
            except Exception:
                await update.message.reply_text(txt, parse_mode='Markdown', reply_markup=kb)
        else:
            await update.message.reply_text(txt, parse_mode='Markdown', reply_markup=kb)
    return ConversationHandler.END

# ----- Admin commands -----
@admin_only
async def cmd_sendpriority(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Usage: /sendpriority <listing_id>
    args = context.args
    if not args:
        await update.message.reply_text('Usage: /sendpriority <listing_id>')
        return
    try:
        lid = int(args[0])
    except ValueError:
        await update.message.reply_text('Invalid listing id.')
        return
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('UPDATE listings SET priority=1 WHERE id=?', (lid,))
    conn.commit()
    conn.close()
    await update.message.reply_text(f'Priority set for listing {lid}.')

@admin_only
async def cmd_removepriority(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    if not args:
        await update.message.reply_text('Usage: /removepriority <listing_id>')
        return
    try:
        lid = int(args[0])
    except ValueError:
        await update.message.reply_text('Invalid listing id.')
        return
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('UPDATE listings SET priority=0 WHERE id=?', (lid,))
    conn.commit()
    conn.close()
    await update.message.reply_text(f'Priority removed for listing {lid}.')

@admin_only
async def cmd_listpending(update: Update, context: ContextTypes.DEFAULT_TYPE):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT id, title, seller_username, price FROM listings WHERE status!='approved' ORDER BY created_at DESC")
    rows = cur.fetchall()
    conn.close()
    if not rows:
        await update.message.reply_text('No pending listings.')
        return
    msg = 'Pending listings:\n'
    for r in rows:
        msg += f'ID:{r[0]} | {r[1]} | @{r[2]} | {r[3]}\n'
    await update.message.reply_text(msg)

# ----- Misc -----
async def show_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        '/sendpriority <id> - Mark listing priority (admin only)\n'
        '/removepriority <id> - Remove priority (admin only)\n'
        '/listpending - Show pending listings (admin only)\n'
    )
    await update.message.reply_text(text)

# ---------- Main ----------
def main():
    application = Application.builder().token(BOT_TOKEN).build()

    # Basic commands
    application.add_handler(CommandHandler('start', start))
    application.add_handler(CommandHandler('help', show_help))

    # Sell conversation
    sell_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex('^Sell 📤$'), sell_start)],
        states={
            CAT: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_category)],
            TITLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_title)],
            DESC: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_desc)],
            LINK: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_link)],
            PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_price)],
            IMAGE: [MessageHandler(filters.PHOTO, sell_image), CommandHandler('skip', sell_skip_image)],
        },
        fallbacks=[CommandHandler('cancel', sell_cancel)],
    )
    application.add_handler(sell_conv)

    # Buy conversation
    buy_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex('^Buy 🛒$'), buy_start)],
        states={
            CAT: [MessageHandler(filters.TEXT & ~filters.COMMAND, browse_category)],
        },
        fallbacks=[CommandHandler('cancel', sell_cancel)],
    )
    application.add_handler(buy_conv)

    # Admin commands
    application.add_handler(CommandHandler('sendpriority', cmd_sendpriority))
    application.add_handler(CommandHandler('removepriority', cmd_removepriority))
    application.add_handler(CommandHandler('listpending', cmd_listpending))

    # Start polling
    logger.info('Starting bot...')
    application.run_polling(allowed_updates=None)

if __name__ == '__main__':
    main()

# ---------- requirements.txt ----------
# python-telegram-bot==20.3

# ---------- Procfile (if using Render worker) ----------
# worker: python render_marketplace_bot.py
