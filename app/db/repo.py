"""Доступ к данным. Ничего, кроме запросов: логика живёт в domain и services.

Фильтр по master_id стоит здесь, а не в обработчиках: забыть его в одном
обработчике из двадцати слишком легко, а цена ошибки — чужие клиенты на экране.
"""

import uuid
from datetime import date, datetime, time

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import BLOCKING_STATUSES, BookingStatus
from app.db.models import (
    Booking,
    Client,
    Master,
    MasterClient,
    Service,
    TimeOff,
    WorkingHours,
)
from app.domain.slots import Interval

# ---------------------------------------------------------------- мастера


async def master_by_slug(session: AsyncSession, slug: str) -> Master | None:
    return await session.scalar(select(Master).where(Master.slug == slug))


async def master_by_tg(session: AsyncSession, tg_user_id: int) -> Master | None:
    return await session.scalar(select(Master).where(Master.tg_user_id == tg_user_id))


async def taken_slugs(session: AsyncSession, prefix: str) -> set[str]:
    rows = await session.scalars(select(Master.slug).where(Master.slug.like(prefix + "%")))
    return set(rows)


# ---------------------------------------------------------------- услуги


async def active_services(session: AsyncSession, master_id: int) -> list[Service]:
    rows = await session.scalars(
        select(Service)
        .where(Service.master_id == master_id, Service.is_active.is_(True))
        .order_by(Service.sort_order, Service.id)
    )
    return list(rows)


async def service_of_master(
    session: AsyncSession, master_id: int, service_id: int
) -> Service | None:
    return await session.scalar(
        select(Service).where(Service.id == service_id, Service.master_id == master_id)
    )


# ---------------------------------------------------------------- расписание


async def working_hours_map(
    session: AsyncSession, master_id: int
) -> dict[int, list[tuple[time, time]]]:
    rows = await session.scalars(
        select(WorkingHours)
        .where(WorkingHours.master_id == master_id)
        .order_by(WorkingHours.weekday, WorkingHours.start_time)
    )
    result: dict[int, list[tuple[time, time]]] = {}
    for row in rows:
        result.setdefault(row.weekday, []).append((row.start_time, row.end_time))
    return result


async def busy_intervals(
    session: AsyncSession, master_id: int, start: datetime, end: datetime
) -> list[Interval]:
    """Записи и выходные, пересекающие период. Всё в UTC."""
    bookings = await session.execute(
        select(Booking.starts_at, Booking.ends_at).where(
            Booking.master_id == master_id,
            Booking.status.in_(BLOCKING_STATUSES),
            Booking.starts_at < end,
            Booking.ends_at > start,
        )
    )
    time_off = await session.execute(
        select(TimeOff.starts_at, TimeOff.ends_at).where(
            TimeOff.master_id == master_id,
            TimeOff.starts_at < end,
            TimeOff.ends_at > start,
        )
    )
    return [Interval(s, e) for s, e in [*bookings, *time_off]]


# ---------------------------------------------------------------- клиенты


async def client_by_tg(session: AsyncSession, tg_user_id: int) -> Client | None:
    return await session.scalar(select(Client).where(Client.tg_user_id == tg_user_id))


async def upsert_client(session: AsyncSession, *, tg_user_id: int, name: str) -> Client:
    client = await client_by_tg(session, tg_user_id)
    if client is None:
        client = Client(tg_user_id=tg_user_id, name=name, is_bot_blocked=False)
        session.add(client)
        await session.flush()
    elif client.is_bot_blocked:
        # Раз написал — значит разблокировал бота.
        client.is_bot_blocked = False
    return client


async def link_of(
    session: AsyncSession, master_id: int, client_id: int
) -> MasterClient | None:
    return await session.scalar(
        select(MasterClient).where(
            MasterClient.master_id == master_id, MasterClient.client_id == client_id
        )
    )


async def upsert_link(
    session: AsyncSession, master_id: int, client_id: int
) -> MasterClient:
    link = await link_of(session, master_id, client_id)
    if link is None:
        link = MasterClient(master_id=master_id, client_id=client_id)
        session.add(link)
        await session.flush()
    return link


# ---------------------------------------------------------------- записи


async def booking_by_id(session: AsyncSession, booking_id: uuid.UUID) -> Booking | None:
    return await session.get(Booking, booking_id)


async def booking_by_idempotency(session: AsyncSession, key: str) -> Booking | None:
    return await session.scalar(select(Booking).where(Booking.idempotency_key == key))


async def future_bookings_of_client(
    session: AsyncSession, master_id: int, client_id: int, now: datetime
) -> list[Booking]:
    rows = await session.scalars(
        select(Booking)
        .where(
            Booking.master_id == master_id,
            Booking.client_id == client_id,
            Booking.starts_at >= now,
            Booking.status.in_(BLOCKING_STATUSES),
        )
        .order_by(Booking.starts_at)
    )
    return list(rows)


async def past_bookings_of_client(
    session: AsyncSession, master_id: int, client_id: int, limit: int = 5
) -> list[Booking]:
    rows = await session.scalars(
        select(Booking)
        .where(
            Booking.master_id == master_id,
            Booking.client_id == client_id,
            Booking.status == BookingStatus.completed,
        )
        .order_by(Booking.starts_at.desc())
        .limit(limit)
    )
    return list(rows)


async def bookings_of_day(
    session: AsyncSession, master_id: int, business_date: date
) -> list[Booking]:
    rows = await session.scalars(
        select(Booking)
        .where(
            Booking.master_id == master_id,
            Booking.business_date == business_date,
            Booking.status.in_(BLOCKING_STATUSES),
        )
        .order_by(Booking.starts_at)
    )
    return list(rows)


async def count_future_bookings(
    session: AsyncSession, master_id: int, client_id: int, now: datetime
) -> int:
    total = await session.scalar(
        select(func.count(Booking.id)).where(
            Booking.master_id == master_id,
            Booking.client_id == client_id,
            Booking.starts_at >= now,
            Booking.status.in_(BLOCKING_STATUSES),
        )
    )
    return total or 0


async def link_of_ref_code(
    session: AsyncSession, master_id: int, ref_code: str
) -> MasterClient | None:
    """Кто пригласил. Код уникален в пределах мастера, не глобально."""
    return await session.scalar(
        select(MasterClient).where(
            MasterClient.master_id == master_id, MasterClient.ref_code == ref_code
        )
    )
