"""Замок на единственный экземпляр бота.

Два процесса, опрашивающих Telegram одним токеном, дерутся за обновления:
сервер отвечает Conflict, aiogram уходит в вечный цикл повторов, и бот
выглядит живым, ничего не отвечая.

Замок берётся в PostgreSQL. Важная тонкость, на которой я обжёгся: при
жёстком убийстве процесса соединение не закрывается, сервер об этом не
знает и держит замок часами — новые запуски отказываются стартовать, и
бот становится незапускаемым. Поэтому у соединения замка включены частые
проверки живости: мёртвого держателя сервер отцепляет за полминуты.
"""

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.config import settings
from app.logging_setup import get_logger

log = get_logger(__name__)

#: Произвольное число, лишь бы совпадало у всех экземпляров.
LOCK_KEY = 774_312_009
#: Старый процесс может ещё доживать — даём ему время уйти.
WAIT_SECONDS = 40
POLL_SECONDS = 2

#: Проверки живости соединения. Без них убитый процесс держит замок,
#: пока операционная система не закроет сокет — это часы.
KEEPALIVE = {
    "keepalives": 1,
    "keepalives_idle": 10,
    "keepalives_interval": 5,
    "keepalives_count": 3,
}

_engine: AsyncEngine | None = None


def _lock_engine() -> AsyncEngine:
    """Отдельное соединение: настройки живости нужны только замку."""
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            settings.database_url, poolclass=None, connect_args=KEEPALIVE
        )
    return _engine


async def acquire(
    wait_seconds: int = WAIT_SECONDS, key: int = LOCK_KEY
) -> AsyncConnection | None:
    """Занимает замок. None означает, что другой экземпляр уже работает.

    Ключ вынесен в параметр ради тестов: с общим ключом они падали бы
    всякий раз, когда рядом работает настоящий бот.
    """
    connection = await _lock_engine().connect()
    left = wait_seconds

    while True:
        taken = await connection.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
        )
        if taken:
            return connection

        if left <= 0:
            await connection.close()
            return None

        log.warning("waiting_for_lock", seconds_left=left)
        await asyncio.sleep(POLL_SECONDS)
        left -= POLL_SECONDS


async def release(
    connection: AsyncConnection | None, key: int = LOCK_KEY
) -> None:
    if connection is None:
        return
    try:
        await connection.execute(
            text("SELECT pg_advisory_unlock(:key)"), {"key": key}
        )
    except Exception as exc:  # noqa: BLE001 — на выходе уже неважно
        log.warning("lock_release_failed", error=str(exc))
    finally:
        await connection.close()
        if _engine is not None:
            await _engine.dispose()
