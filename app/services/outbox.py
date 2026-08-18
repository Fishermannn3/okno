"""Очередь исходящих сообщений.

Прямые вызовы Telegram API из планировщика запрещены: всё, что уходит
клиенту по расписанию, кладётся сюда. Уникальный dedup_key — единственное,
что спасает от двойного напоминания после перезапуска, а напоминание,
пришедшее дважды в семь утра, стоит мастеру клиента.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import OutboxStatus
from app.db.models import Client, Outbox

#: Маркетинговых сообщений на клиента в месяц. Транзакционные лимитом не режутся.
MARKETING_LIMIT_PER_MONTH = 4
MAX_ATTEMPTS = 5


async def enqueue(
    session: AsyncSession,
    *,
    chat_id: int,
    kind: str,
    dedup_key: str,
    scheduled_at: datetime,
    payload: dict | None = None,
    master_id: int | None = None,
    client_id: int | None = None,
    is_marketing: bool = False,
) -> Outbox | None:
    """Ставит задачу в очередь. None означает «уже стоит» — это не ошибка."""
    entry = Outbox(
        master_id=master_id,
        client_id=client_id,
        chat_id=chat_id,
        kind=kind,
        payload=payload or {},
        is_marketing=is_marketing,
        dedup_key=dedup_key,
        scheduled_at=scheduled_at,
        status=OutboxStatus.scheduled,
        attempts=0,
    )
    try:
        async with session.begin_nested():
            session.add(entry)
            await session.flush()
    except IntegrityError:
        return None
    return entry


async def cancel(session: AsyncSession, dedup_prefix: str) -> int:
    """Снимает ещё не отправленные задачи — например, при отмене записи."""
    rows = await session.scalars(
        select(Outbox).where(
            Outbox.dedup_key.like(dedup_prefix + "%"),
            Outbox.status == OutboxStatus.scheduled,
        )
    )
    count = 0
    for entry in rows:
        entry.status = OutboxStatus.cancelled
        count += 1
    await session.flush()
    return count


async def due(session: AsyncSession, now: datetime, limit: int = 50) -> list[Outbox]:
    rows = await session.scalars(
        select(Outbox)
        .where(Outbox.status == OutboxStatus.scheduled, Outbox.scheduled_at <= now)
        .order_by(Outbox.scheduled_at)
        .limit(limit)
    )
    return list(rows)


async def marketing_allowed(
    session: AsyncSession, client_id: int, now: datetime | None = None
) -> bool:
    """Не больше четырёх маркетинговых в месяц: иначе бот превращается в спам."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=30)
    sent = await session.scalar(
        select(func.count(Outbox.id)).where(
            Outbox.client_id == client_id,
            Outbox.is_marketing.is_(True),
            Outbox.status == OutboxStatus.sent,
            Outbox.sent_at >= since,
        )
    )
    if (sent or 0) >= MARKETING_LIMIT_PER_MONTH:
        return False

    client = await session.get(Client, client_id)
    return client is not None and not client.is_bot_blocked


def mark_sent(entry: Outbox, now: datetime) -> None:
    entry.status = OutboxStatus.sent
    entry.sent_at = now
    entry.error = None


def mark_failed(entry: Outbox, error: str, *, retry_at: datetime | None = None) -> None:
    entry.attempts += 1
    entry.error = error[:500]
    if retry_at is not None and entry.attempts < MAX_ATTEMPTS:
        entry.status = OutboxStatus.scheduled
        entry.scheduled_at = retry_at
    elif entry.attempts >= MAX_ATTEMPTS:
        entry.status = OutboxStatus.failed
