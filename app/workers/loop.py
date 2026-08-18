"""Фоновый цикл: планирование и отправка.

Живёт внутри процесса бота — отдельный воркер и брокер сообщений при
десятках мастеров были бы лишними движущимися частями. Всё, что нужно
для перехода на очередь задач, уже есть: планировщик идемпотентен,
а состояние лежит в таблице outbox, а не в памяти.
"""

import asyncio
from datetime import UTC, datetime

from aiogram import Bot

from app.db.session import SessionFactory
from app.logging_setup import get_logger
from app.services import waitlist
from app.workers import planner, sender

log = get_logger(__name__)

TICK_SECONDS = 30
#: Планирование тяжелее отправки, поэтому реже.
PLAN_EVERY_TICKS = 4


async def tick(bot: Bot, *, plan: bool, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    stats: dict[str, int] = {}

    if plan:
        async with SessionFactory() as session:
            stats |= await planner.plan_all(session, now)
            released = await waitlist.expire_offers(session, now)
            stats["waitlist_released"] = len(released)
            await session.commit()

    async with SessionFactory() as session:
        stats |= await sender.send_due(bot, session, now)
        await session.commit()

    return stats


async def run_forever(bot: Bot) -> None:
    counter = 0
    log.info("worker_started", tick_seconds=TICK_SECONDS)

    while True:
        try:
            stats = await tick(bot, plan=counter % PLAN_EVERY_TICKS == 0)
            if any(stats.values()):
                log.info("worker_tick", **stats)
        except asyncio.CancelledError:
            log.info("worker_stopped")
            raise
        except Exception as exc:  # noqa: BLE001 — цикл не должен умирать
            log.exception("worker_tick_failed", error=str(exc))

        counter += 1
        await asyncio.sleep(TICK_SECONDS)
