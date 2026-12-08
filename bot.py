"""Telegram bot: AI agent bilan suhbat.

Polling rejimida ishlaydi. Qo'shimcha health-check serveri Render/Railway
kabi platformalarda xizmat portni "eshitishi" uchun kerak.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from dotenv import load_dotenv
from telegram import ReplyKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s %(name)s %(levelname)s: %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("primp").setLevel(logging.WARNING)  # qidiruv kutubxonasi loglari
logger = logging.getLogger(__name__)

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

agent = None  # main() da yaratiladi
locks: dict[int, asyncio.Lock] = {}
derslik_ctx: dict[int, str] = {}  # /derslik dan keyin mavzu raqami uchun kontekst
pending: dict[int, str] = {}  # tugmadan keyingi kutish (weather/quiz)
voice_on: set[int] = set()  # ovozli rejim yoqilgan foydalanuvchilar
voice_voice: dict[int, str] = {}  # foydalanuvchi tanlagan ovoz
# 🎤 Ovozlar ro'yxati — /ovoz ro'yxat bilan ko'rish, /ovoz <raqam> bilan tanlash
VOICE_LIST = [
    ("Madina — o'zbek, ayol ⭐", "uz-UZ-MadinaNeural"),
    ("Sardor — o'zbek, erkak", "uz-UZ-SardorNeural"),
    ("Emel — turk, ayol", "tr-TR-EmelNeural"),
    ("Ahmet — turk, erkak", "tr-TR-AhmetNeural"),
    ("Banu — ozarbayjon, ayol", "az-AZ-BanuNeural"),
    ("Babek — ozarbayjon, erkak", "az-AZ-BabekNeural"),
    ("Aigul — qozog', ayol", "kk-KZ-AigulNeural"),
    ("Daulet — qozog', erkak", "kk-KZ-DauletNeural"),
    ("Svetlana — rus, ayol", "ru-RU-SvetlanaNeural"),
    ("Dmitry — rus, erkak", "ru-RU-DmitryNeural"),
]
DEFAULT_VOICE = "uz-UZ-MadinaNeural"  # ⭐ yangi default ovoz


def voice_list_text() -> str:
    lines = ["🎤 Ovozlar ro'yxati (raqam yozib tanlang):", ""]
    for i, (label, vid) in enumerate(VOICE_LIST, 1):
        mark = " ←" if vid == DEFAULT_VOICE else ""
        lines.append(f"{i}. {label}{mark}")
    lines += ["", "Tanlash: /ovoz 3", "Yopish: /ovoz"]
    return "\n".join(lines)
_sweeper_task: asyncio.Task | None = None

# ——— Tugmali menyu (boshqa botlardagi kabi) ———
KEYBOARD = ReplyKeyboardMarkup(
    [
        ["📚 Darsliklar", "🎓 Test rejimi"],
        ["🌤 Ob-havo", "⏰ Eslatma"],
        ["ℹ️ Vazifalar", "🔊 Ovozli rejim"],
    ],
    resize_keyboard=True,
    is_persistent=True,
)

VAZIFALAR_MATNI = (
    "🤖 Bilimdon — vazifalari:\n\n"
    "📚 Darsliklar — 13 fan bo'yicha mavzular, formulalar va nazariya\n"
    "🎓 Test rejimi — mavzu bo'yicha savollar, javoblarni baholash\n"
    "🌤 Ob-havo — bugungi ob-havo va 3 kunlik prognoz\n"
    "🔍 Qidiruv — internetdan joriy ma'lumot (yangilik, fakt)\n"
    "📸 Rasm — masalani qadam-baqadam yechish, tavsiflash\n"
    "⏰ Eslatmalar — \"30 daqiqadan keyin meni eslat\"\n"
    "🧠 Savol-javob — sun'iy intellekt bilan suhbat\n"
    "🕐 Sana va vaqt — Asia/Tashkent\n"
    "🔊 Ovozli rejim — javoblar ovozli xabar bo'ladi (/ovoz)\n"
    "🎤 Ovozli xabar — so'rovingizni eshitib, tushunib javob beradi\n"
    "🔔 /uygontirish — budilnik tovushi (bildirishnoma ovozi qilib qo'ying)\n\n"
    "🎯 ASOSIY 5 VAZIFA:\n"
    "1. 🧠 Savol-javob (sun'iy intellekt)\n"
    "2. 🌤 Ob-havo (joriy ma'lumot)\n"
    "3. ⏰ Eslatmalar (bot o'zi xabar yuboradi)\n"
    "4. 📚 Darsliklar (13 fan bo'yicha)\n"
    "5. 🎓 Test rejimi (/quiz)\n\n"
    "Pastdagi tugmalar orqali tezda foydalanishingiz mumkin 👇"
)

MAX_MESSAGE = 4000  # Telegram xabar limiti — 4096


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("BUYRUQ: /start chat=%s", update.effective_chat.id)
    await update.message.reply_text(
        "Salom! Men Bilimdonman — talabalarning AI yordamchisi. 🤖\n\n"
        + VAZIFALAR_MATNI
        + "\n\nBuyruqlar: /derslik, /quiz, /reset, /vazifalar",
        reply_markup=KEYBOARD,
    )
    logger.info("JAVOB YUBORILDI: /start chat=%s", update.effective_chat.id)


async def cmd_vazifalar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("BUYRUQ: /vazifalar chat=%s", update.effective_chat.id)
    await update.message.reply_text(VAZIFALAR_MATNI, reply_markup=KEYBOARD)


# Tugma matni → amal
async def _btn_derslik(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from darsliklar import subjects_list

    pending[update.effective_user.id] = "derslik_list"
    await update.message.reply_text(
        subjects_list()
        + "\n\nFaningiz raqamini yoki nomini yozing:\n"
        "1 yoki Matematika\n2 yoki Fizika\n"
        "Yoki: /derslik Matematika",
        reply_markup=KEYBOARD,
    )


async def _btn_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pending[update.effective_user.id] = "quiz"
    await update.message.reply_text(
        "🎓 Test rejimi!\n\nQaysi mavzudan test kerak?\n"
        "Mavzu nomini yozing: Algebra, Fizika, Informatika...",
        reply_markup=KEYBOARD,
    )


async def _btn_weather(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pending[update.effective_user.id] = "weather"
    await update.message.reply_text(
        "🌤 Ob-havo!\n\nQaysi shaharning ob-havosi kerak?\n"
        "Shahar nomini yozing: Toshkent, Samarqand, Buxoro...",
        reply_markup=KEYBOARD,
    )


async def _btn_reminder(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "⏰ Eslatma qo'yish!\n\nMisol:\n"
        "\"30 daqiqadan keyin meni eslat\"\n"
        "\"Ertaga soat 9 da imtihonga eslat\"",
        reply_markup=KEYBOARD,
    )


async def _btn_info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(VAZIFALAR_MATNI, reply_markup=KEYBOARD)


async def cmd_ovoz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ovozli rejim: /ovoz — yoqish/yopish, /ovoz ro'yxat, /ovoz <raqam>."""
    uid = update.effective_user.id
    arg = (context.args[0].lower() if context.args else "").strip()

    # Ovozlar ro'yxatini ko'rsatish
    if arg in ("royxat", "ro'yxat", "list", "ro'yxat"):
        await update.message.reply_text(voice_list_text(), reply_markup=KEYBOARD)
        return

    # Raqam bilan ovoz tanlash (1-10) — avtomatik yoqadi
    if arg.isdigit() and 1 <= int(arg) <= len(VOICE_LIST):
        idx = int(arg) - 1
        label, vid = VOICE_LIST[idx]
        voice_voice[uid] = vid
        voice_on.add(uid)
        msg = f"🎤 Ovoz tanlandi: {label}\n🔊 Ovozli rejim: YOQILDI!\n\nBoshqa ovoz: /ovoz ro'yxat"
        logger.info("OVOZ TANLANDI: user=%s → %s", uid, vid)
        await update.message.reply_text(msg, reply_markup=KEYBOARD)
        return

    # Eski nomlar (erkak/ayol) — saqlab qo'yildi
    legacy = {"erkak": "uz-UZ-SardorNeural", "ayol": "uz-UZ-MadinaNeural"}
    if arg in legacy:
        voice_voice[uid] = legacy[arg]
        voice_on.add(uid)
        name = "Sardor (o'zbek, erkak)" if arg == "erkak" else "Madina (o'zbek, ayol)"
        msg = f"🎤 Ovoz: {name}\n🔊 Ovozli rejim: YOQILDI! /ovoz ro'yxat — boshqa ovozlar"
        await update.message.reply_text(msg, reply_markup=KEYBOARD)
        return

    # Noto'g'ri argument — ro'yxatni ko'rsat
    if arg:
        await update.message.reply_text(
            "Bunday ovoz topilmadi.\n\n" + voice_list_text(), reply_markup=KEYBOARD
        )
        return

    # Oddiy yoqish/yopish
    if uid in voice_on:
        voice_on.discard(uid)
        msg = "🔊 Ovozli rejim: O'CHIRILDI — javoblar yozma bo'ladi."
        logger.info("OVOZ REJIMI: user=%s → o'chirilgan", uid)
    else:
        voice_on.add(uid)
        voice_voice.setdefault(uid, DEFAULT_VOICE)
        name = next(
            (lbl for lbl, vid in VOICE_LIST if vid == voice_voice[uid]), "Madina"
        )
        msg = (
            "🔊 Ovozli rejim: YOQILDI!\n\n"
            f"🎤 Ovoz: {name}\n"
            "Boshqa ovozlar: /ovoz ro'yxat\n"
            "Yopish: yana bir marta /ovoz"
        )
        logger.info("OVOZ REJIMI: user=%s → yoqilgan", uid)
    await update.message.reply_text(msg, reply_markup=KEYBOARD)


async def cmd_uygontirish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Budilnik tovushini yuboradi — telefonda bildirishnoma ovozi qilib saqlanadi."""
    import edge_tts

    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.UPLOAD_DOCUMENT)
    text = (
        "Uyg'oning! Uyg'oning! Uyg'oning! Kech qolyapsiz! "
        "Bilimdon bot aytmoqda!"
    )
    audio = b""
    for attempt in range(2):
        try:
            tts = edge_tts.Communicate(text, voice=DEFAULT_VOICE, rate="+15%")
            await tts.save("/tmp/bilimdon_alarm_tone.mp3")
            with open("/tmp/bilimdon_alarm_tone.mp3", "rb") as f:
                audio = f.read()
            break
        except Exception:
            if attempt == 0:
                await asyncio.sleep(2)
            else:
                raise
    if not audio:
        return
    await update.message.reply_audio(
        audio,
        title="Bilimdon budilnik",
        performer="Bilimdon",
        caption=(
            "🔔 Budilnik tovushi tayyor!\n\n"
            "📱 Uni bildirishnoma ovozi qilib qo'ying:\n"
            "1.Audio faylni saqlang (⋮ → Saqlash)\n"
            "2. Bilimdon chatida: ⋮ → Bildirishnoma ovozi\n"
            "3. Shu faylni tanlang\n\n"
            "Keyin eslatma vaqtida tovush O'ZI chiqadi! 🔊"
        ),
    )
    logger.info("BUDILNIK TOVUSHI YUBORILDI: chat=%s", update.effective_chat.id)


async def _send_voice_reply(update: Update, text: str) -> None:
    """Matnni o'zbekcha ovozli xabar qilib yuboradi (edge-tts)."""
    import edge_tts

    uid = update.effective_user.id
    voice = voice_voice.get(uid, DEFAULT_VOICE)
    chunk = text[:700]
    if len(text) > 700:
        chunk += "... davomi matnda."
    audio = b""
    for attempt in range(2):  # vaqtinchalik uzilishlarga qarshi 1 qayta urinish
        try:
            tts = edge_tts.Communicate(chunk, voice=voice)
            await tts.save("/tmp/bilimdon_voice.mp3")
            with open("/tmp/bilimdon_voice.mp3", "rb") as f:
                audio = f.read()
            break
        except Exception:
            if attempt == 0:
                logger.warning("Ovoz yaratishda xato, qayta uriniladi...")
                await asyncio.sleep(2)
            else:
                raise
    if not audio:
        return
    await update.message.reply_voice(voice=audio)
    logger.info(
        "OVOZLI JAVOB: chat=%s ovoz=%s bayt=%s",
        update.effective_chat.id,
        voice,
        len(audio),
    )


BUTTON_ACTIONS = {
    "📚 Darsliklar": _btn_derslik,
    "🎓 Test rejimi": _btn_quiz,
    "🌤 Ob-havo": _btn_weather,
    "⏰ Eslatma": _btn_reminder,
    "ℹ️ Vazifalar": _btn_info,
    "🔊 Ovozli rejim": cmd_ovoz,
}


async def _reply_with_agent(update: Update, context: ContextTypes.DEFAULT_TYPE,
                            user_text: str) -> None:
    """Agentni chaqirib, javobni yuboruvchi umumiy yordamchi."""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    logger.info("XABAR KELDI: chat=%s user=%s text=%r", chat_id, user_id, user_text)

    # /derslik dan keyin faqat raqam yozilsa — darslik kontekstini qo'shamiz
    if user_text.strip().isdigit() and user_id in derslik_ctx:
        user_text = (
            f"{derslik_ctx[user_id]}\n\n"
            f"Yuqoridagi darslikdan foydalanuvchi {user_text.strip()}-mavzuni "
            f"tanladi. Ushbu mavzuni darslik tarzida o'qit: maqsad, nazariya, "
            f"ko'rgazmali misol, mustaqil mashqlar va javoblar."
        )

    lock = locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        stop = asyncio.Event()
        typing_task = asyncio.create_task(_keep_typing(context.bot, chat_id, stop))
        try:
            reply = await asyncio.to_thread(agent.run, user_id, chat_id, user_text)
        finally:
            stop.set()
            typing_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await typing_task

    logger.info("AGENT JAVOB BERDI: chat=%s len=%s", chat_id, len(reply or ""))
    if not reply:
        reply = "Javob bo'sh qaytdi. Iltimos, qayta urinib ko'ring."
    for i in range(0, len(reply), MAX_MESSAGE):
        await update.message.reply_text(reply[i : i + MAX_MESSAGE])
        logger.info(
            "JAVOB YUBORILDI: chat=%s bo'lak=%s/%s",
            chat_id,
            i // MAX_MESSAGE + 1,
            (len(reply) - 1) // MAX_MESSAGE + 1,
        )

    # Ovozli rejim yoqilgan bo'lsa — birinchi bo'lakni ovozli ham yuboramiz
    if user_id in voice_on:
        try:
            await _send_voice_reply(update, reply)
        except Exception:
            logger.exception("Ovozli javob yuborishda xatolik (matn yuborildi)")


async def cmd_derslik(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Darslik rejimi: /derslik <fan> — fan bo'yicha darsliklar bazasidan."""
    from darsliklar import find_subject, format_derslik, subjects_list

    topic = " ".join(context.args).strip() if context.args else ""
    logger.info("BUYRUQ: /derslik chat=%s fan=%r", update.effective_chat.id, topic)

    if not topic:
        await update.message.reply_text(
            subjects_list()
            + "\n\nMisol: /derslik Matematika\n"
            "Yoki: /derslik Fizika\n\n"
            "Mavzu raqamini yozsangiz — batafsil darslik beraman."
        )
        return

    found = find_subject(topic)
    if found:
        subject, data = found
        # Keyingi xabar ("3" raqami) uchun kontekstni saqlaymiz
        derslik_ctx[update.effective_user.id] = format_derslik(subject, data)
        await update.message.reply_text(derslik_ctx[update.effective_user.id])
        return

    # Bazada yo'q fan — AI o'zi qurib beradi
    await _reply_with_agent(
        update, context,
        f"Darslik rejimi. \"{topic}\" fani bo'yicha darslik boshla: "
        f"avval asosiy mavzular ro'yxatini ber.",
    )


async def cmd_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Test rejimi: /quiz <mavzu> — bot savollarni birma-bir beradi."""
    topic = " ".join(context.args).strip() if context.args else ""
    logger.info("BUYRUQ: /quiz chat=%s topic=%r", update.effective_chat.id, topic)
    if not topic:
        await update.message.reply_text(
            "Mavzuni yozing, masalan:\n"
            "/quiz Algebra\n"
            "/quiz Informatika\n"
            "/quiz Botanika"
        )
        return
    await _reply_with_agent(
        update, context,
        f"Mavzu: {topic}. Menga ushbu mavzu bo'yicha imtihonga tayyorlanish "
        f"uchun test tuz. Savollarni birma-bir so'ra (test rejimi).",
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await cmd_start(update, context)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("BUYRUQ: /reset chat=%s", update.effective_chat.id)
    if agent is not None:
        agent.reset(update.effective_user.id)
    derslik_ctx.pop(update.effective_user.id, None)
    await update.message.reply_text("Suhbat tozalandi. Qaytadan boshlaymiz!")
    logger.info("JAVOB YUBORILDI: /reset chat=%s", update.effective_chat.id)


async def _keep_typing(bot, chat_id: int, stop: asyncio.Event) -> None:
    """Agent ishlagan payt "yozmoqda..." indikatorini saqlaydi."""
    while not stop.is_set():
        try:
            await asyncio.wait_for(
                bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING),
                timeout=5,
            )
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=4)
        except asyncio.TimeoutError:
            pass


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_text = update.effective_message.text  # tahrirlangan xabar uchun ham
    user_id = update.effective_user.id
    message = update.effective_message

    # 🎤 Ovozli xabar (STT): eshit → transkript → davom et
    voice_msg = message.voice or message.audio
    if voice_msg:
        if agent is None:
            await message.reply_text(
                "Bot hozir ishga tushyapti — bir ozdan keyin qayta yuboring.",
                reply_markup=KEYBOARD,
            )
            return
        await context.bot.send_chat_action(
            update.effective_chat.id, ChatAction.TYPING
        )
        try:
            tg_file = await context.bot.get_file(voice_msg.file_id)
            audio = bytes(await tg_file.download_as_bytearray())
            transcript = await asyncio.to_thread(agent.transcribe, audio)
        except Exception:
            logger.exception("Ovozni transkript qilishda xatolik")
            transcript = ""
        if not transcript:
            await message.reply_text(
                "🎤 Ovozni tushunmadim. Iltimos, matn yozing yoki qayta yuboring.",
                reply_markup=KEYBOARD,
            )
            return
        await message.reply_text(f"🎤 Eshitdim:\n«{transcript}»")
        logger.info("OVOZLI SO'ROV: user=%s → %s", user_id, transcript[:80])
        user_text = transcript

    # Tugma bosilganda — tegishli amal
    btn = BUTTON_ACTIONS.get(user_text.strip()) if user_text else None
    if btn:
        pending.pop(user_id, None)
        await btn(update, context)
        return

    # Tugmadan keyingi kutish (ob-havo shahri / test mavzusi / darslik ro'yxati)
    intent = pending.get(user_id, None)

    # Darslik ro'yxatidan fan tanlash: raqam yoki nom
    if intent == "derslik_list":
        from darsliklar import DARSLIKLAR, find_subject, format_derslik

        pending.pop(user_id, None)
        subject = None
        data = None
        if user_text.strip().isdigit():
            idx = int(user_text.strip())
            subjects = list(DARSLIKLAR)
            if 1 <= idx <= len(subjects):
                subject = subjects[idx - 1]
                data = DARSLIKLAR[subject]
        else:
            found = find_subject(user_text)
            if found:
                subject, data = found
        if not data:
            await update.message.reply_text(
                "Fan topilmadi. Ro'yxatdan raqam (1-13) yoki nom yozing.\n"
                "Misol: 1 yoki Matematika",
                reply_markup=KEYBOARD,
            )
            return
        text = format_derslik(subject, data)
        derslik_ctx[user_id] = text
        await update.message.reply_text(text, reply_markup=KEYBOARD)
        logger.info("DARSLIK TANLANDI: user=%s fan=%s", user_id, subject)
        return

    intent = pending.pop(user_id, None)
    if intent == "weather" and not user_text.startswith("/"):
        user_text = (
            f"Ob-havo so'rovi: \"{user_text}\" shahri bo'yicha bugungi ob-havo va "
            f"3 kunlik prognozni get_weather bilan ol. Shahar topilmasa — so'ra."
        )
    elif intent == "quiz" and not user_text.startswith("/"):
        user_text = f"Test rejimi: \"{user_text}\" mavzusi bo'yicha test tuz, 1-savolni ber."

    await _reply_with_agent(update, context, user_text)


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Rasm kelsa — Gemini vision bilan tavsiflaydi."""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    photo = update.effective_message.photo[-1]  # eng yuqori sifatli variant
    logger.info(
        "RASM KELDI: chat=%s size=%sx%s", chat_id, photo.width, photo.height
    )

    lock = locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        tg_file = await photo.get_file()
        data = bytes(await tg_file.download_as_bytearray())
        logger.info("RASM YUKLANDI: chat=%s bayt=%s", chat_id, len(data))

        stop = asyncio.Event()
        typing_task = asyncio.create_task(_keep_typing(context.bot, chat_id, stop))
        try:
            reply = await asyncio.to_thread(agent.describe_photo, user_id, chat_id, data)
        finally:
            stop.set()
            typing_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await typing_task

    logger.info("RASM TAVSIFI TAYYOR: chat=%s len=%s", chat_id, len(reply or ""))
    if not reply:
        reply = "Rasmni tavsiflab bo'lmadi."
    for i in range(0, len(reply), MAX_MESSAGE):
        await update.message.reply_text(reply[i : i + MAX_MESSAGE])
    logger.info("JAVOB YUBORILDI (rasm): chat=%s", chat_id)


async def on_other(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Matn bo'lmagan yoki noma'lum buyruq — foydalanuvchiga yo'l ko'rsatadi."""
    msg = update.effective_message
    logger.info("MATNSIZ XABAR: chat=%s", update.effective_chat.id)
    if msg:
        await msg.reply_text(
            "Matn yoki rasm yuboring — ikkalasiga ham javob beraman.\n\n"
            "Misol: \"Hozir soat nechi?\" yoki rasm yoki \"/start\""
        )


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("XATO: %s", context.error, exc_info=context.error)


def _start_health_server() -> None:
    """Oddiy health-check serveri (platformalar uchun port ochiq bo'lishi shart)."""
    port = int(os.getenv("PORT", "8080"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

        def do_HEAD(self):  # noqa: N802
            # Monitoring xizmatlari (UptimeRobot va boshqalar) HEAD so'rov yuboradi
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):  # loglarni to'ldirmaslik uchun
            pass

    def _run() -> None:
        try:
            HTTPServer(("0.0.0.0", port), Handler).serve_forever()
        except Exception:
            logger.exception("Health server to'xtadi")

    threading.Thread(target=_run, daemon=True).start()
    logger.info("Health server port %d da ishlayapti", port)


async def on_startup(app: Application) -> None:
    """Eslatmalarni vaqti kelganda yuboruvchi fon vazifasi."""

    async def sweeper() -> None:
        while True:
            await asyncio.sleep(5)
            for r in agent.reminders.pop_due():
                try:
                    await app.bot.send_message(
                        chat_id=r["chat_id"],
                        text=f"⏰ Eslatma:\n{r['text']}",
                    )
                    logger.info("ESLATMA YUBORILDI: chat=%s", r["chat_id"])
                except Exception:
                    logger.exception("Eslatma yuborilmadi")
                    continue

                # 🎤 Ovozli eslatma — matnni ovozli o'qib beradi (uyg'ontirish uchun)
                try:
                    import edge_tts

                    voice = voice_voice.get(r["chat_id"], DEFAULT_VOICE)
                    audio = b""
                    for attempt in range(2):
                        try:
                            tts = edge_tts.Communicate(
                                r["text"][:700], voice=voice
                            )
                            await tts.save("/tmp/bilimdon_alarm.mp3")
                            with open("/tmp/bilimdon_alarm.mp3", "rb") as f:
                                audio = f.read()
                            break
                        except Exception:
                            if attempt == 0:
                                await asyncio.sleep(2)
                            else:
                                raise
                    if audio:
                        await app.bot.send_voice(
                            chat_id=r["chat_id"], voice=audio
                        )
                        logger.info(
                            "OVOZLI ESLATMA: chat=%s ovoz=%s", r["chat_id"], voice
                        )
                except Exception:
                    logger.exception("Ovozli eslatma yuborilmadi")

    global _sweeper_task
    _sweeper_task = asyncio.create_task(sweeper())


def main() -> None:
    global agent

    if not TOKEN:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN topilmadi. .env faylga TELEGRAM_BOT_TOKEN=... qo'shing "
            "(namuna: .env.example faylga qarang)."
        )

    from agent import Agent  # .env yuklangandan keyin

    agent = Agent()

    _start_health_server()

    app = Application.builder().token(TOKEN).post_init(on_startup).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("quiz", cmd_quiz))
    app.add_handler(CommandHandler("derslik", cmd_derslik))
    app.add_handler(CommandHandler("vazifalar", cmd_vazifalar))
    app.add_handler(CommandHandler("ovoz", cmd_ovoz))
    app.add_handler(CommandHandler("uygontirish", cmd_uygontirish))
    app.add_handler(
        MessageHandler(
            (filters.TEXT & ~filters.COMMAND) | filters.VOICE | filters.AUDIO,
            on_message,
        )
    )
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    # Oxirgi: rasm/matn bo'lmagan yoki noma'lum buyruq
    app.add_handler(MessageHandler(filters.ALL, on_other))
    app.add_error_handler(on_error)

    logger.info("Bot ishga tushdi (model: %s)", agent.model)
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
