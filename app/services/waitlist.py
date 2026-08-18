"""Лист ожидания — механизм, который возвращает потерянные окна.

Отменённый слот не должен просто исчезать. Он предлагается тем, кто ждал,
волнами по три человека: первый нажавший забирает, остальные остаются в
листе. Удалять заявку проигравшего нельзя — это наказание за медленную
реакцию, а он пригодится на следующем окне.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import LoyaltyTier, WaitlistStatus
from app.db.models import Master, MasterClient, Service, WaitlistEntry

WAVE_SIZE = 3
WAVE_TTL_MIN = 20
#: Горящее окно — предлагаем сразу всем, ждать волнами уже некогда.
BURNING_HOURS = 6
BURNING_TTL_MIN = 45
BURNING_WAVE = 10
MAX_HORIZON_DAYS = 30


@dataclass(frozen=True, slots=True)
class Offer:
    entry: WaitlistEntry
    starts_at: datetime
    expires_at: datetime


async def join(
    session: AsyncSession,
    *,
    master: Master,
    client_id: int,
    service: Service,
    date_from: date,
    date_to: date,
    hour_from: int | None = None,
    hour_to: int | None = None,
) -> WaitlistEntry:
    existing = await session.scalar(
        select(WaitlistEntry).where(
            WaitlistEntry.master_id == master.id,
            WaitlistEntry.client_id == client_id,
            WaitlistEntry.service_id == service.id,
            WaitlistEntry.status.in_((WaitlistStatus.active, WaitlistStatus.offered)),
        )
    )
    if existing is not None:
        existing.date_from = date_from
        existing.date_to = date_to
        existing.pref_hour_from = hour_from
        existing.pref_hour_to = hour_to
        await session.flush()
        return existing

    entry = WaitlistEntry(
        master_id=master.id,
        client_id=client_id,
        service_id=service.id,
        date_from=date_from,
        date_to=date_to,
        pref_hour_from=hour_from,
        pref_hour_to=hour_to,
        status=WaitlistStatus.active,
    )
    session.add(entry)
    await session.flush()
    return entry


async def candidates_for(
    session: AsyncSession,
    *,
    master: Master,
    starts_at: datetime,
    duration_min: int,
    tz,
    exclude_client_id: int | None = None,
) -> list[WaitlistEntry]:
    """Кто ждал именно это окно. VIP вперёд, дальше живая очередь."""
    local = starts_at.astimezone(tz)
    day = local.date()

    rows = await session.execute(
        select(WaitlistEntry, MasterClient.tier)
        .outerjoin(
            MasterClient,
            (MasterClient.master_id == WaitlistEntry.master_id)
            & (MasterClient.client_id == WaitlistEntry.client_id),
        )
        .join(Service, Service.id == WaitlistEntry.service_id)
        .where(
            WaitlistEntry.master_id == master.id,
            WaitlistEntry.status == WaitlistStatus.active,
            WaitlistEntry.date_from <= day,
            WaitlistEntry.date_to >= day,
            Service.duration_min + Service.buffer_min <= duration_min,
            Service.is_active.is_(True),
        )
    )

    matched: list[tuple[int, int, WaitlistEntry]] = []
    for entry, tier in rows:
        if exclude_client_id is not None and entry.client_id == exclude_client_id:
            continue
        if entry.pref_hour_from is not None and local.hour < entry.pref_hour_from:
            continue
        if entry.pref_hour_to is not None and local.hour > entry.pref_hour_to:
            continue
        vip_rank = 0 if tier is LoyaltyTier.vip else 1
        matched.append((vip_rank, entry.id, entry))

    matched.sort(key=lambda item: (item[0], item[1]))
    return [entry for _, _, entry in matched]


def wave_params(starts_at: datetime, now: datetime) -> tuple[int, int]:
    """Сколько человек зовём и сколько минут ждём ответа."""
    hours_left = (starts_at - now).total_seconds() / 3600
    if hours_left < BURNING_HOURS:
        return BURNING_WAVE, BURNING_TTL_MIN
    return WAVE_SIZE, WAVE_TTL_MIN


async def make_offers(
    session: AsyncSession,
    entries: list[WaitlistEntry],
    *,
    starts_at: datetime,
    now: datetime | None = None,
) -> list[Offer]:
    now = now or datetime.now(UTC)
    size, ttl = wave_params(starts_at, now)
    expires_at = now + timedelta(minutes=ttl)

    offers: list[Offer] = []
    for entry in entries[:size]:
        entry.status = WaitlistStatus.offered
        entry.offered_slot_start = starts_at
        entry.offer_expires_at = expires_at
        offers.append(Offer(entry=entry, starts_at=starts_at, expires_at=expires_at))

    await session.flush()
    return offers


async def expire_offers(session: AsyncSession, now: datetime | None = None) -> list[WaitlistEntry]:
    """Просроченные предложения возвращаются в очередь — для следующей волны."""
    now = now or datetime.now(UTC)
    rows = await session.scalars(
        select(WaitlistEntry).where(
            WaitlistEntry.status == WaitlistStatus.offered,
            WaitlistEntry.offer_expires_at <= now,
        )
    )
    released = []
    for entry in rows:
        entry.status = WaitlistStatus.active
        entry.offered_slot_start = None
        entry.offer_expires_at = None
        released.append(entry)
    await session.flush()
    return released


async def drop_stale(session: AsyncSession, today: date) -> int:
    """Заявки, чей диапазон уже прошёл, закрываются сами."""
    rows = await session.scalars(
        select(WaitlistEntry).where(
            WaitlistEntry.status.in_((WaitlistStatus.active, WaitlistStatus.offered)),
            WaitlistEntry.date_to < today,
        )
    )
    count = 0
    for entry in rows:
        entry.status = WaitlistStatus.expired
        count += 1
    await session.flush()
    return count


async def active_entry(
    session: AsyncSession, entry_id: int, client_id: int
) -> WaitlistEntry | None:
    entry = await session.get(WaitlistEntry, entry_id)
    if entry is None or entry.client_id != client_id:
        return None
    return entry
