"""Отправка из очереди.

Telegram держит около 30 сообщений в секунду на бота и примерно одно в
секунду в один чат. Рассылка на двести клиентов занимает десять секунд и
обязана переживать перезапуск: прогресс живёт в таблице, а не в памяти.
"""

import asyncio
from datetime import UTC, datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import OutboxStatus
from app.db.models import Client
from app.logging_setup import get_logger
from app.services import outbox
from app.workers.render import render

log = get_logger(__name__)

#: 20 в секунду вместо предельных 30 — с запасом на всплески.
SEND_PAUSE_SEC = 0.05
BATCH = 40


async def send_due(
    bot: Bot, session: AsyncSession, now: datetime | None = None, limit: int = BATCH
) -> dict[str, int]:
    now = now or datetime.now(UTC)
    stats = {"sent": 0, "skipped": 0, "failed": 0}

    for entry in await outbox.due(session, now, limit):
        rendered = await render(session, entry)
        if rendered is None:
            # Сообщение потеряло смысл: запись отменили, окно заняли.
            entry.status = OutboxStatus.cancelled
            stats["skipped"] += 1
            continue

        text, markup = rendered
        try:
            await bot.send_message(entry.chat_id, text, reply_markup=markup)
        except TelegramRetryAfter as exc:
            outbox.mark_failed(
                entry,
                f"429 retry_after={exc.retry_after}",
                retry_at=now + timedelta(seconds=exc.retry_after + 1),
            )
            stats["failed"] += 1
            await session.flush()
            # Лимит общий на бота: продолжать в этот тик бессмысленно.
            break
        except TelegramForbiddenError:
            await _mark_blocked(session, entry.client_id)
            entry.status = OutboxStatus.cancelled
            entry.error = "bot blocked"
            stats["skipped"] += 1
        except TelegramBadRequest as exc:
            outbox.mark_failed(entry, str(exc))
            stats["failed"] += 1
        except Exception as exc:  # noqa: BLE001 — одна плохая задача не роняет тик
            outbox.mark_failed(entry, str(exc), retry_at=now + timedelta(minutes=5))
            stats["failed"] += 1
            log.warning("send_failed", kind=entry.kind, error=str(exc))
        else:
            outbox.mark_sent(entry, now)
            stats["sent"] += 1

        await session.flush()
        await asyncio.sleep(SEND_PAUSE_SEC)

    return stats


async def _mark_blocked(session: AsyncSession, client_id: int | None) -> None:
    if client_id is None:
        return
    client = await session.get(Client, client_id)
    if client is not None:
        client.is_bot_blocked = True
        log.info("client_blocked_bot", client_id=client_id)
