"""Запуск бота опросом: python -m app.bot

Опрос вместо вебхука убирает из ежедневной работы публичный адрес, домен,
сертификат и туннель. Бот сам спрашивает Telegram «есть новое?».
Вебхук вернётся при выкатке на сервер — обработчики от этого не меняются.
"""

import asyncio
import sys
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramNetworkError
from sqlalchemy import text

from app.bot import commands, single_instance
from app.bot.dispatcher import build_bot, build_dispatcher
from app.config import settings
from app.db.session import SessionFactory, dispose_engine
from app.logging_setup import get_logger, setup_logging
from app.runtime import configure_event_loop
from app.workers.loop import run_forever

log = get_logger(__name__)

#: Сколько ждать сеть после старта. Docker Desktop поднимает сеть
#: заметно позже контейнера, особенно на холодной загрузке.
TELEGRAM_WAIT_SECONDS = 600
NETWORK_RETRY_SECONDS = 10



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


async def _refresh_master_menus(bot: Bot) -> None:
    """Мастера видят свой набор команд, все остальные — только /start."""
    from app.db import repo

    async with SessionFactory() as session:
        for master, _ in await repo.all_masters(session):
            await commands.apply_for_master(bot, master.tg_user_id)


async def wait_for_telegram(bot: Bot):
    """Ждёт, пока появится связь с Telegram.

    После загрузки Windows сеть поднимается позже контейнера. Раньше бот
    падал на первом же обращении, Docker его перезапускал, и так по кругу —
    шесть падений подряд, а снаружи это выглядело как «бот лежит».
    Отсутствие сети сразу после старта — ожидаемое состояние, а не ошибка.
    """
    deadline = TELEGRAM_WAIT_SECONDS
    while True:
        try:
            return await bot.get_me()
        except TelegramNetworkError as exc:
            if deadline <= 0:
                raise
            log.warning(
                "waiting_for_network", seconds_left=deadline, error=type(exc).__name__
            )
            await asyncio.sleep(NETWORK_RETRY_SECONDS)
            deadline -= NETWORK_RETRY_SECONDS


async def run(bot: Bot, dp: Dispatcher) -> None:
    me = await wait_for_telegram(bot)

    # Вебхук и опрос взаимоисключающи: Telegram ответит 409, если не снять.
    await bot.delete_webhook(drop_pending_updates=True)
    await commands.apply_default(bot)
    await _refresh_master_menus(bot)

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

    # Пустой ADMIN_IDS — молчаливая ловушка: админские команды просто не
    # отвечают, и владелец решает, что их нет. Пусть это будет видно в логе.
    if not settings.admins:
        log.warning("admins_not_set", hint="ADMIN_IDS пуст — /stats и /masters молчат")

    # Два процесса с одним токеном дерутся за обновления: Telegram отвечает
    # Conflict, aiogram уходит в вечный цикл повторов, и бот выглядит живым,
    # ничего не отвечая. Лучше честно не запуститься.
    lock = await single_instance.acquire()
    if lock is None:
        log.error("another_instance_running")
        await dispose_engine()
        sys.exit("Бот уже запущен другим процессом. Второй экземпляр не нужен.")

    bot = build_bot()
    dp = await build_dispatcher()
    try:
        await run(bot, dp)
    finally:
        await bot.session.close()
        await single_instance.release(lock)
        await dispose_engine()


if __name__ == "__main__":
    configure_event_loop()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nОстановлен.")
