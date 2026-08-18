"""Статистика отношений мастера с клиентом.

Здесь считаются визиты, выручка, цикл и статус. От этих цифр зависит
реактивация: если их не обновлять при закрытии дня, бот начнёт звать
людей, которые были вчера, и молчать о тех, кто пропал.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import BookingStatus, LoyaltyTier
from app.db.models import Booking, MasterClient
from app.db.repo import upsert_link

#: Границы статусов. Стоят мастеру ноль, а работают сильнее баллов.
REGULAR_FROM = 3
VIP_FROM = 8
DORMANT_DAYS = 90
#: Меньше двух визитов — цикл считать не из чего.
MIN_VISITS_FOR_CYCLE = 2


async def register_visit(
    session: AsyncSession, *, master_id: int, booking: Booking, now: datetime | None = None
) -> MasterClient:
    now = now or datetime.now(UTC)
    link = await upsert_link(session, master_id, booking.client_id)

    link.visits_count += 1
    link.lifetime_revenue = Decimal(link.lifetime_revenue) + Decimal(booking.total_due)
    link.last_visit_at = booking.starts_at
    if link.first_visit_at is None:
        link.first_visit_at = booking.starts_at

    link.avg_cycle_days = await _average_cycle(session, master_id, booking.client_id)
    link.tier = _tier_for(link.visits_count, link.last_visit_at, now)

    await session.flush()
    return link


async def register_no_show(
    session: AsyncSession, *, master_id: int, client_id: int
) -> MasterClient:
    link = await upsert_link(session, master_id, client_id)
    link.no_show_count += 1
    await session.flush()
    return link


def _tier_for(visits: int, last_visit: datetime | None, now: datetime) -> LoyaltyTier:
    if last_visit is not None and (now - last_visit).days >= DORMANT_DAYS:
        return LoyaltyTier.dormant
    if visits >= VIP_FROM:
        return LoyaltyTier.vip
    if visits >= REGULAR_FROM:
        return LoyaltyTier.regular
    return LoyaltyTier.newbie


async def _average_cycle(
    session: AsyncSession, master_id: int, client_id: int
) -> int | None:
    """Цикл этого клиента, а не справочный цикл услуги.

    У одной клиентки 21 день, у другой 35 — усреднённое число портит
    впечатление обеим.
    """
    rows = await session.scalars(
        select(Booking.starts_at)
        .where(
            Booking.master_id == master_id,
            Booking.client_id == client_id,
            Booking.status == BookingStatus.completed,
        )
        .order_by(Booking.starts_at.desc())
        .limit(6)
    )
    visits = list(rows)
    if len(visits) < MIN_VISITS_FOR_CYCLE:
        return None

    gaps = [
        (earlier - later).days
        for later, earlier in zip(visits[1:], visits, strict=False)
        if (earlier - later).days > 0
    ]
    if not gaps:
        return None
    return round(sum(gaps) / len(gaps))


async def refresh_dormant(session: AsyncSession, now: datetime | None = None) -> int:
    """Ночная сверка статусов: кто перестал ходить, тот спящий."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=DORMANT_DAYS)
    rows = await session.scalars(
        select(MasterClient).where(
            MasterClient.last_visit_at.isnot(None),
            MasterClient.last_visit_at < cutoff,
            MasterClient.tier != LoyaltyTier.dormant,
        )
    )
    count = 0
    for link in rows:
        link.tier = LoyaltyTier.dormant
        count += 1
    await session.flush()
    return count
