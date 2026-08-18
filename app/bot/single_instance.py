"""Замок на единственный экземпляр бота.

Два процесса, опрашивающих Telegram одним токеном, дерутся за обновления:
сервер отвечает Conflict, aiogram уходит в вечный цикл повторов, и бот
выглядит живым, ничего не отвечая. Ровно так он и падал.

Замок берётся в PostgreSQL. Файловый оставил бы мусор после аварийного
завершения, а этот отпускается сам, как только рвётся соединение.
"""

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.session import engine
from app.logging_setup import get_logger

log = get_logger(__name__)

#: Произвольное число, лишь бы совпадало у всех экземпляров.
LOCK_KEY = 774_312_009
#: Старый процесс может ещё доживать — даём ему время уйти.
WAIT_SECONDS = 30
POLL_SECONDS = 2


async def acquire(wait_seconds: int = WAIT_SECONDS) -> AsyncConnection | None:
    """Занимает замок. None означает, что другой экземпляр уже работает."""
    deadline = wait_seconds
    connection = await engine.connect()

    while True:
        taken = await connection.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}
        )
        if taken:
            return connection

        if deadline <= 0:
            await connection.close()
            return None

        log.warning("waiting_for_lock", seconds_left=deadline)
        await asyncio.sleep(POLL_SECONDS)
        deadline -= POLL_SECONDS


async def release(connection: AsyncConnection | None) -> None:
    if connection is None:
        return
    try:
        await connection.execute(
            text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY}
        )
    except Exception as exc:  # noqa: BLE001 — на выходе уже неважно
        log.warning("lock_release_failed", error=str(exc))
    finally:
        await connection.close()
