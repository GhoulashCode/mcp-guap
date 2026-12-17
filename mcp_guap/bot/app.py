"""Entrypoint for the GUAP personal Telegram bot (`guap-bot`)."""

from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

from .ai_chat import AiChatEngine
from .config import BotConfig, load_bot_config, load_dotenv_file
from .formatters import chunk_text
from .handlers import build_router
from .monitor import run_monitor_loop
from .session import GuapSessionManager
from .state import BotStateStore

logger = logging.getLogger(__name__)

BOT_COMMANDS = [
    BotCommand(command="dashboard", description="Единый дашборд (pro + ЛМС)"),
    BotCommand(command="schedule", description="Пары на сегодня"),
    BotCommand(command="tomorrow", description="Пары на завтра"),
    BotCommand(command="week", description="Расписание на неделю"),
    BotCommand(command="session", description="Расписание экзаменов сессии"),
    BotCommand(command="tasks", description="Несданные задания (pro.guap.ru)"),
    BotCommand(command="lms", description="Курсы, события и чаты ЛМС"),
    BotCommand(command="notices", description="Объявления pro.guap.ru"),
    BotCommand(command="marks", description="Зачётная книжка и журналы"),
    BotCommand(command="check", description="Проверить обновления сейчас"),
    BotCommand(command="clear", description="Очистить историю ИИ-чата"),
    BotCommand(command="menu", description="Показать главное меню"),
]


async def run_bot(config: BotConfig) -> None:
    bot = Bot(token=config.bot_token)
    dp = Dispatcher()

    session = GuapSessionManager(username=config.guap_username, password=config.guap_password)
    store = BotStateStore(config.state_file)
    ai_chat = AiChatEngine(config.ai, session)

    router = build_router(
        allowed_user_id=config.allowed_user_id,
        session=session,
        store=store,
        ai_chat=ai_chat,
    )
    dp.include_router(router)

    await bot.set_my_commands(BOT_COMMANDS)

    async def send_html(text: str) -> None:
        for chunk in chunk_text(text):
            await bot.send_message(
                chat_id=config.allowed_user_id,
                text=chunk,
                parse_mode=ParseMode.HTML,
            )

    stop_event = asyncio.Event()
    monitor_task = asyncio.create_task(
        run_monitor_loop(
            send_html=send_html,
            session=session,
            store=store,
            poll_interval_minutes=config.poll_interval_minutes,
            digest_hour=config.digest_hour,
            stop_event=stop_event,
        )
    )

    logger.info(
        "GUAP Telegram bot started (allowed_user_id=%s, ai_chat=%s, poll=%sm, digest_hour=%s)",
        config.allowed_user_id,
        config.ai.model if config.ai.enabled else "disabled",
        config.poll_interval_minutes,
        config.digest_hour,
    )

    try:
        await dp.start_polling(bot)
    finally:
        stop_event.set()
        monitor_task.cancel()
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    load_dotenv_file()

    try:
        config = load_bot_config()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    try:
        asyncio.run(run_bot(config))
    except KeyboardInterrupt:
        logger.info("Shutting down GUAP Telegram bot.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
