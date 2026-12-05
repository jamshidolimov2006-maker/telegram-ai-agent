"""Telegram bot: AI agent bilan suhbat.

Polling rejimida ishlaydi. Qo'shimcha health-check serveri Render/Railway
kabi platformalarda xizmat portni "eshitishi" uchun kerak.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from dotenv import load_dotenv
from telegram import Update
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
_sweeper_task: asyncio.Task | None = None

MAX_MESSAGE = 4000  # Telegram xabar limiti — 4096


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Salom! Men AI agentman.\n\n"
        "Menga istalgan savol yozing — webdan qidirib, sana/vaqt aytib, "
        "eslatma qo'yib beraman.\n\n"
        "Misol:\n"
        "• \"Toshkentda bugun ob-havo qanday?\"\n"
        "• \"Hozir nechi bo'ldi?\"\n"
        "• \"20 daqiqadan keyin meni eslat\"\n\n"
        "Buyruqlar:\n"
        "/reset — suhbatni yangidan boshlash\n"
        "/help — yordam"
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await cmd_start(update, context)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if agent is not None:
        agent.reset(update.effective_user.id)
    await update.message.reply_text("Suhbat tozalandi. Qaytadan boshlaymiz!")


async def _keep_typing(bot, chat_id: int, stop: asyncio.Event) -> None:
    """Agent ishlagan payt "yozmoqda..." indikatorini saqlaydi."""
    while not stop.is_set():
        try:
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=4)
        except asyncio.TimeoutError:
            pass


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    user_text = update.message.text

    # Xuddiy foydalanuvchining xabarlari ketma-ket ishlanadi
    lock = locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        stop = asyncio.Event()
        typing_task = asyncio.create_task(_keep_typing(context.bot, chat_id, stop))
        try:
            reply = await asyncio.to_thread(agent.run, user_id, chat_id, user_text)
        finally:
            stop.set()
            await typing_task

    # Javob Juda uzun bo'lsa bo'laklarga bo'linadi (Telegram limiti 4096)
    if not reply:
        reply = "Javob bo'sh qaytdi. Iltimos, qayta urinib ko'ring."
    for i in range(0, len(reply), MAX_MESSAGE):
        await update.message.reply_text(reply[i : i + MAX_MESSAGE])


def _start_health_server() -> None:
    """Oddiy health-check serveri (platformalar uchun port ochiq bo'lishi shart)."""
    port = int(os.getenv("PORT", "8080"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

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
                except Exception:
                    logger.exception("Eslatma yuborilmadi")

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
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))

    logger.info("Bot ishga tushdi (model: %s)", agent.model)
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
