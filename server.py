import os
import logging
from contextlib import asynccontextmanager
from http import HTTPStatus

from fastapi import FastAPI, Request, Response
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
import yt_dlp
import asyncio

# -------------------- التحقق من المتغيرات البيئية --------------------
TOKEN = os.environ.get('TOKEN')
if not TOKEN:
    raise ValueError("Please set the TOKEN environment variable.")

WEBHOOK_URL = os.environ.get('WEBHOOK_URL')
if not WEBHOOK_URL:
    raise ValueError("Please set the WEBHOOK_URL environment variable. It should be the URL of your Cyclic app (e.g., https://your-app.cyclic.app).")

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# -------------------- منطق البوت (نفس الكود السابق) --------------------
users_db = {}

async def download_media(url, quality, is_audio=False):
    output_path = f"downloads/{int(asyncio.get_event_loop().time())}"
    os.makedirs(output_path, exist_ok=True)
    if is_audio or quality == 'mp3':
        ydl_opts = {
            'format': 'bestaudio/best',
            'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '320'}],
            'outtmpl': f'{output_path}/%(title)s.%(ext)s',
            'quiet': True,
        }
    else:
        fmt = 'bestvideo[height<=1080]+bestaudio/best[height<=1080]' if quality == '1080' else 'bestvideo[height<=720]+bestaudio/best[height<=720]'
        ydl_opts = {
            'format': fmt,
            'merge_output_format': 'mp4',
            'outtmpl': f'{output_path}/%(title)s.%(ext)s',
            'quiet': True,
        }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            if is_audio or quality == 'mp3':
                filename = filename.rsplit('.', 1)[0] + '.mp3'
            return filename
    except Exception as e:
        logger.error(f"Download error: {e}")
        return None

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    users_db[user.id] = {"name": user.first_name, "downloads": 0}
    keyboard = [
        [InlineKeyboardButton("📥 تنزيل فيديو", callback_data="video")],
        [InlineKeyboardButton("🎵 تنزيل صوت", callback_data="audio")],
        [InlineKeyboardButton("🌟 اشتراك - 4.99$", callback_data="buy")],
        [InlineKeyboardButton("💳 فودافون كاش", callback_data="cash")],
        [InlineKeyboardButton("📊 إحصائيات", callback_data="stats")]
    ]
    await update.message.reply_text(
        f"🎉 مرحباً {user.first_name}!\nأرسل رابط فيديو أو موسيقى",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    if data == "video":
        await query.edit_message_text("🎬 أرسل رابط فيديو")
        context.user_data['expected'] = 'video'
    elif data == "audio":
        await query.edit_message_text("🎵 أرسل رابط لتحويله إلى MP3")
        context.user_data['expected'] = 'audio'
    elif data == "buy":
        await query.edit_message_text("🌟 اشتراك مميز - 4.99$\nللدفع عبر فودافون كاش: 01012345678")
    elif data == "cash":
        await query.edit_message_text("💳 رقم فودافون كاش: 01012345678")
    elif data == "stats":
        user_id = query.from_user.id
        if user_id in users_db:
            await query.edit_message_text(f"📊 تنزيلاتك: {users_db[user_id]['downloads']}")
        else:
            await query.edit_message_text("❌ أرسل /start أولاً")
    elif data in ["1080", "720", "mp3"]:
        url = context.user_data.get('last_url')
        if not url:
            await query.edit_message_text("❌ لم يتم العثور على رابط")
            return
        await query.edit_message_text(f"⏳ جاري تنزيل الملف بجودة {data}...")
        is_audio = (data == 'mp3')
        file_path = await download_media(url, data, is_audio)
        if file_path and os.path.exists(file_path):
            try:
                with open(file_path, 'rb') as f:
                    if is_audio:
                        await context.bot.send_audio(chat_id=query.from_user.id, audio=f, title=os.path.basename(file_path))
                    else:
                        await context.bot.send_video(chat_id=query.from_user.id, video=f, supports_streaming=True)
                user_id = query.from_user.id
                if user_id in users_db:
                    users_db[user_id]["downloads"] += 1
                os.remove(file_path)
                os.rmdir(os.path.dirname(file_path))
            except Exception as e:
                await query.message.reply_text(f"❌ فشل الإرسال: {str(e)}")
        else:
            await query.message.reply_text("❌ فشل التنزيل. تأكد من الرابط.")

async def message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user_id = update.effective_user.id
    if user_id not in users_db:
        await update.message.reply_text("❌ أرسل /start أولاً")
        return
    if "http" in text:
        context.user_data['last_url'] = text
        keyboard = [
            [InlineKeyboardButton("📹 1080p", callback_data="1080")],
            [InlineKeyboardButton("📹 720p", callback_data="720")],
            [InlineKeyboardButton("🎵 MP3", callback_data="mp3")]
        ]
        await update.message.reply_text(
            "✅ تم استلام الرابط!\nاختر الجودة:",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    else:
        await update.message.reply_text("❌ أرسل رابط صحيح (يبدأ بـ http)")

# -------------------- إعداد تطبيق FastAPI مع webhook --------------------
ptb = (
    Application.builder()
    .updater(None)  # تعطيل updater لأننا سنستخدم webhook
    .token(TOKEN)
    .read_timeout(7)
    .get_updates_read_timeout(42)
    .build()
)

ptb.add_handler(CommandHandler("start", start))
ptb.add_handler(CallbackQueryHandler(button))
ptb.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message))

@asynccontextmanager
async def lifespan(_: FastAPI):
    # بدء التشغيل وتعيين webhook
    await ptb.bot.setWebhook(WEBHOOK_URL)
    async with ptb:
        await ptb.start()
        logger.info(f"Bot started. Webhook set to {WEBHOOK_URL}")
        yield
    # عند الإغلاق
    await ptb.stop()
    logger.info("Bot stopped.")

app = FastAPI(lifespan=lifespan)

@app.post("/")
async def process_update(request: Request):
    req = await request.json()
    update = Update.de_json(req, ptb.bot)
    await ptb.process_update(update)
    return Response(status_code=HTTPStatus.OK)

@app.get("/")
async def root():
    return {"status": "ok", "message": "Bot is running!"}