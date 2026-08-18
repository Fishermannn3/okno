"""Запуск бота опросом: python -m app.bot

Опрос вместо вебхука убирает из ежедневной работы публичный адрес, домен,
сертификат и туннель. Бот сам спрашивает Telegram «есть новое?».
Вебхук вернётся при выкатке на сервер — обработчики от этого не меняются.
"""

import asyncio
import sys
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand
from sqlalchemy import text

from app.bot.dispatcher import build_bot, build_dispatcher
from app.config import settings
from app.db.session import SessionFactory, dispose_engine
from app.logging_setup import get_logger, setup_logging
from app.runtime import configure_event_loop
from app.workers.loop import run_forever

log = get_logger(__name__)

COMMANDS = [
    BotCommand(command="start", description="Начать"),
    BotCommand(command="menu", description="Кабинет мастера"),
    BotCommand(command="today", description="Записи на сегодня"),
    BotCommand(command="tomorrow", description="Записи на завтра"),
    BotCommand(command="prices", description="Услуги и цены"),
    BotCommand(command="hours", description="Часы работы"),
    BotCommand(command="off", description="Выходной или отпуск"),
    BotCommand(command="clients", description="База клиентов"),
    BotCommand(command="close", description="Закрыть день"),
    BotCommand(command="money", description="Деньги и план"),
    BotCommand(command="profile", description="Профиль и адрес"),
    BotCommand(command="link", description="Ссылка для клиентов"),
    BotCommand(command="subscription", description="Подписка"),
]


async def check_database() -> None:
    """Лучше внятная строка сейчас, чем стена трассировки при первом клиенте."""
    try:
        async with SessionFactory() as session:
            await session.execute(text("SELECT 1 FROM masters LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if "UndefinedTable" in name or "ProgrammingError" in name:
            sys.exit("База пуста. Накатите миграции: alembic upgrade head")
        sys.exit(f"База недоступна ({name}). Проверьте DATABASE_URL в .env")


async def run(bot: Bot, dp: Dispatcher) -> None:
    # Вебхук и опрос взаимоисключающи: Telegram ответит 409, если не снять.
    await bot.delete_webhook(drop_pending_updates=True)
    await bot.set_my_commands(COMMANDS)

    me = await bot.get_me()
    log.info("polling_started", bot=me.username, id=me.id)
    print(f"Бот @{me.username} запущен. Остановить — Ctrl+C")

    # Напоминания и рассылки идут в том же процессе: отдельный воркер и брокер
    # при десятках мастеров были бы лишними движущимися частями.
    worker = asyncio.create_task(run_forever(bot))
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker


async def main() -> None:
    setup_logging()

    if not settings.bot_configured:
        sys.exit("BOT_TOKEN пуст. Заполните .env")

    await check_database()

    bot = build_bot()
    dp = await build_dispatcher()
    try:
        await run(bot, dp)
    finally:
        await bot.session.close()
        await dispose_engine()


if __name__ == "__main__":
    configure_event_loop()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nОстановлен.")
