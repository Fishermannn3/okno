"""Доступ к данным. Ничего, кроме запросов: логика живёт в domain и services.

Фильтр по master_id стоит здесь, а не в обработчиках: забыть его в одном
обработчике из двадцати слишком легко, а цена ошибки — чужие клиенты на экране.
"""

import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import BLOCKING_STATUSES, BookingStatus
from app.db.models import (
    Booking,
    Client,
    DayClosure,
    Master,
    MasterClient,
    Payment,
    Photo,
    Review,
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


async def next_busy_start(
    session: AsyncSession, master_id: int, after: datetime, *, exclude: uuid.UUID
) -> datetime | None:
    """Когда мастер занята в следующий раз. None — до конца горизонта свободна.

    Нужно, чтобы при подтверждении предлагать только то время, которое
    действительно влезает: кнопка «3 часа», после которой база откажет,
    хуже, чем её отсутствие.
    """
    booking_start = await session.scalar(
        select(func.min(Booking.starts_at)).where(
            Booking.master_id == master_id,
            Booking.status.in_(BLOCKING_STATUSES),
            Booking.starts_at >= after,
            Booking.id != exclude,
        )
    )
    off_start = await session.scalar(
        select(func.min(TimeOff.starts_at)).where(
            TimeOff.master_id == master_id,
            TimeOff.starts_at >= after,
        )
    )
    moments = [m for m in (booking_start, off_start) if m is not None]
    return min(moments) if moments else None


# ---------------------------------------------------------------- клиенты


async def client_by_tg(session: AsyncSession, tg_user_id: int) -> Client | None:
    return await session.scalar(select(Client).where(Client.tg_user_id == tg_user_id))


async def upsert_client(
    session: AsyncSession, *, tg_user_id: int, name: str, username: str | None = None
) -> Client:
    client = await client_by_tg(session, tg_user_id)
    if client is None:
        client = Client(
            tg_user_id=tg_user_id, name=name, username=username, is_bot_blocked=False
        )
        session.add(client)
        await session.flush()
        return client

    if client.is_bot_blocked:
        # Раз написал — значит разблокировал бота.
        client.is_bot_blocked = False
    # Ник меняют, и старый в ссылке ведёт в никуда или к чужому человеку.
    if username != client.username:
        client.username = username
    return client


async def create_ghost_client(
    session: AsyncSession, *, name: str, phone: str | None = None
) -> Client:
    """Клиентка, которой нет в Telegram: пришла из инстаграма или по звонку.

    Телефон нужен не для связи, а чтобы позже узнать её же, когда она
    всё-таки откроет бота по ссылке мастера, и не завести второй карточкой.
    """
    client = Client(tg_user_id=None, name=name, phone=phone, is_bot_blocked=False)
    session.add(client)
    await session.flush()
    return client


async def client_by_phone(session: AsyncSession, phone: str) -> Client | None:
    return await session.scalar(
        select(Client).where(Client.phone == phone, Client.tg_user_id.is_(None))
    )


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


async def days_overview(
    session: AsyncSession, master_id: int, first: date, last: date
) -> dict[date, tuple[int, bool]]:
    """По дню: сколько записей и закрыт ли он. Двумя запросами на весь отрезок."""
    counts = await session.execute(
        select(Booking.business_date, func.count(Booking.id))
        .where(
            Booking.master_id == master_id,
            Booking.business_date.between(first, last),
            Booking.status != BookingStatus.cancelled_by_client,
            Booking.status != BookingStatus.cancelled_by_master,
        )
        .group_by(Booking.business_date)
    )
    closed = set(
        await session.scalars(
            select(DayClosure.business_date).where(
                DayClosure.master_id == master_id,
                DayClosure.business_date.between(first, last),
            )
        )
    )
    return {day: (count, day in closed) for day, count in counts}


async def bookings_with_details(
    session: AsyncSession, bookings: list[Booking]
) -> tuple[dict, dict]:
    """Услуги и клиенты для готового списка записей — двумя запросами.

    Иначе получается цикл в цикле: строка списка тянет свой session.get, и
    день из десяти записей стоит два десятка обращений к базе.
    """
    if not bookings:
        return {}, {}

    services = await session.scalars(
        select(Service).where(Service.id.in_({b.service_id for b in bookings}))
    )
    clients = await session.scalars(
        select(Client).where(Client.id.in_({b.client_id for b in bookings}))
    )
    return {s.id: s for s in services}, {c.id: c for c in clients}


async def upcoming_bookings(
    session: AsyncSession, master_id: int, since: datetime, limit: int = 40
) -> list[Booking]:
    """Все будущие записи подряд, от ближайшей.

    Предел стоит не ради базы, а ради Telegram: и длина сообщения, и число
    кнопок под ним конечны. Лучше показать ближайшие и честно сказать, что
    остальные не поместились, чем оборвать сообщение на середине.
    """
    rows = await session.scalars(
        select(Booking)
        .where(
            Booking.master_id == master_id,
            Booking.status.in_(BLOCKING_STATUSES),
            Booking.ends_at > since,
        )
        .order_by(Booking.starts_at)
        .limit(limit)
    )
    return list(rows)


async def count_upcoming(
    session: AsyncSession, master_id: int, since: datetime
) -> int:
    return await session.scalar(
        select(func.count(Booking.id)).where(
            Booking.master_id == master_id,
            Booking.status.in_(BLOCKING_STATUSES),
            Booking.ends_at > since,
        )
    )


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


# ---------------------------------------------------------------- прайс и часы


async def all_services(session: AsyncSession, master_id: int) -> list[Service]:
    """Включая скрытые — мастеру нужно видеть всё, что у неё есть."""
    rows = await session.scalars(
        select(Service)
        .where(Service.master_id == master_id)
        .order_by(Service.is_active.desc(), Service.sort_order, Service.id)
    )
    return list(rows)


async def replace_working_hours(
    session: AsyncSession, master_id: int, weekday: int, intervals: list[tuple[time, time]]
) -> None:
    """Полная замена дня: пустой список означает выходной."""
    await session.execute(
        delete(WorkingHours).where(
            WorkingHours.master_id == master_id, WorkingHours.weekday == weekday
        )
    )
    for start_time, end_time in intervals:
        session.add(
            WorkingHours(
                master_id=master_id,
                weekday=weekday,
                start_time=start_time,
                end_time=end_time,
            )
        )
    await session.flush()


async def add_time_off(
    session: AsyncSession, master_id: int, starts_at: datetime, ends_at: datetime, reason: str
) -> TimeOff:
    entry = TimeOff(
        master_id=master_id, starts_at=starts_at, ends_at=ends_at, reason=reason
    )
    session.add(entry)
    await session.flush()
    return entry


async def upcoming_time_off(
    session: AsyncSession, master_id: int, since: datetime, limit: int = 10
) -> list[TimeOff]:
    rows = await session.scalars(
        select(TimeOff)
        .where(TimeOff.master_id == master_id, TimeOff.ends_at >= since)
        .order_by(TimeOff.starts_at)
        .limit(limit)
    )
    return list(rows)


# ---------------------------------------------------------------- клиенты мастера


async def master_clients(
    session: AsyncSession, master_id: int, limit: int = 30
) -> list[tuple[MasterClient, Client]]:
    rows = await session.execute(
        select(MasterClient, Client)
        .join(Client, Client.id == MasterClient.client_id)
        .where(MasterClient.master_id == master_id)
        .order_by(MasterClient.last_visit_at.desc().nullslast(), MasterClient.id.desc())
        .limit(limit)
    )
    return [(link, client) for link, client in rows]


async def client_stats(
    session: AsyncSession, master_id: int, client_id: int
) -> tuple[int, Decimal, datetime | None]:
    """Визиты, суммарная выручка и дата последнего визита."""
    row = await session.execute(
        select(
            func.count(Booking.id),
            func.coalesce(func.sum(Booking.total_due), 0),
            func.max(Booking.starts_at),
        ).where(
            Booking.master_id == master_id,
            Booking.client_id == client_id,
            Booking.status == BookingStatus.completed,
        )
    )
    visits, revenue, last = row.one()
    return visits, Decimal(revenue), last


async def all_masters(session: AsyncSession) -> list[tuple[Master, int]]:
    """Все мастера с числом записей — для админского списка."""
    rows = await session.execute(
        select(Master, func.count(Booking.id))
        .outerjoin(Booking, Booking.master_id == Master.id)
        .group_by(Master.id)
        .order_by(Master.id)
    )
    return [(master, count) for master, count in rows]


async def masters_with_active_plan(
    session: AsyncSession, now: datetime
) -> list[Master]:
    """Мастера с оплаченной или пробной подпиской.

    Автоматика работает только для них: напоминания и рассылки — это ровно
    то, за что платят.
    """
    rows = await session.scalars(
        select(Master).where(Master.is_active.is_(True), Master.plan_until > now)
    )
    return list(rows)


async def platform_stats(session: AsyncSession, now: datetime) -> dict[str, int]:
    """Сводка по всему боту — то, что владелец смотрит раз в день."""
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    async def count(stmt) -> int:
        return int(await session.scalar(stmt) or 0)

    return {
        "masters": await count(select(func.count(Master.id))),
        "paid": await count(
            select(func.count(Master.id)).where(
                Master.plan_until > now, Master.is_trial.is_(False)
            )
        ),
        "trial": await count(
            select(func.count(Master.id)).where(
                Master.plan_until > now, Master.is_trial.is_(True)
            )
        ),
        "expired": await count(
            select(func.count(Master.id)).where(
                (Master.plan_until <= now) | (Master.plan_until.is_(None))
            )
        ),
        "clients": await count(select(func.count(Client.id))),
        "bookings_week": await count(
            select(func.count(Booking.id)).where(Booking.created_at >= week_ago)
        ),
        "bookings_total": await count(select(func.count(Booking.id))),
        "no_shows_month": await count(
            select(func.count(Booking.id)).where(
                Booking.status == BookingStatus.no_show,
                Booking.starts_at >= month_ago,
            )
        ),
        "active_schedules": await count(
            select(func.count(func.distinct(Booking.master_id))).where(
                Booking.created_at >= week_ago
            )
        ),
    }


async def revenue_processed(session: AsyncSession, since: datetime) -> Decimal:
    """Сколько денег прошло через бот — главный аргумент при продлении."""
    from app.db.models import Payment

    total = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount * Payment.direction), 0)).where(
            Payment.created_at >= since
        )
    )
    return Decimal(total or 0)


# ---------------------------------------------------------------- витрина


PHOTO_LIMITS = {"place": 5, "directions": 3, "work": 12}


async def add_photo(
    session: AsyncSession, *, master_id: int, kind: str, tg_file_id: str
) -> Photo | None:
    """Добавляет фото в витрину. None означает, что лимит исчерпан."""
    existing = await photos_of(session, master_id, kind)
    if len(existing) >= PHOTO_LIMITS.get(kind, 10):
        return None

    photo = Photo(
        master_id=master_id,
        kind=kind,
        tg_file_id=tg_file_id,
        sort_order=len(existing),
        is_public=True,
    )
    session.add(photo)
    await session.flush()
    return photo


async def photos_of(session: AsyncSession, master_id: int, kind: str) -> list[Photo]:
    rows = await session.scalars(
        select(Photo)
        .where(
            Photo.master_id == master_id,
            Photo.kind == kind,
            Photo.tg_file_id.isnot(None),
        )
        .order_by(Photo.sort_order, Photo.id)
    )
    return list(rows)


async def photo_counts(session: AsyncSession, master_id: int) -> dict[str, int]:
    rows = await session.execute(
        select(Photo.kind, func.count(Photo.id))
        .where(Photo.master_id == master_id, Photo.tg_file_id.isnot(None))
        .group_by(Photo.kind)
    )
    # .all() обязателен: у Result есть .keys(), поэтому dict() принимает его
    # за словарь и падает на попытке обратиться по ключу.
    return dict(rows.all())


async def clear_photos(session: AsyncSession, master_id: int, kind: str) -> int:
    result = await session.execute(
        delete(Photo).where(Photo.master_id == master_id, Photo.kind == kind)
    )
    await session.flush()
    return result.rowcount or 0


async def reviews_summary(
    session: AsyncSession, master_id: int, limit: int = 5
) -> tuple[int, float, list[Review]]:
    """Сколько оценок, средняя и последние отзывы с текстом."""
    row = await session.execute(
        select(func.count(Review.id), func.coalesce(func.avg(Review.rating), 0)).where(
            Review.master_id == master_id
        )
    )
    count, average = row.one()

    rows = await session.scalars(
        select(Review)
        .where(Review.master_id == master_id, Review.text.isnot(None))
        .order_by(Review.created_at.desc())
        .limit(limit)
    )
    return int(count), float(average), list(rows)


async def admin_master_card(
    session: AsyncSession, master_id: int, now: datetime
) -> dict | None:
    """Всё о мастере одним запросом — что заполнено и чем живёт.

    Владельцу нужно видеть не только «зарегистрировался», но и дошёл ли
    человек до рабочего состояния: есть ли адрес, правил ли прайс,
    записывается ли к нему кто-нибудь.
    """
    master = await session.get(Master, master_id)
    if master is None:
        return None

    week_ago = now - timedelta(days=7)

    async def count(stmt) -> int:
        return int(await session.scalar(stmt) or 0)

    services = await session.scalars(
        select(Service).where(Service.master_id == master_id).order_by(Service.sort_order)
    )
    services = list(services)

    hours = await working_hours_map(session, master_id)
    photos = await photo_counts(session, master_id)
    reviews_count, reviews_avg, _ = await reviews_summary(session, master_id)

    last_booking = await session.scalar(
        select(func.max(Booking.created_at)).where(Booking.master_id == master_id)
    )
    last_closure = await session.scalar(
        select(func.max(DayClosure.closed_at)).where(DayClosure.master_id == master_id)
    )
    revenue = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount * Payment.direction), 0)).where(
            Payment.master_id == master_id
        )
    )

    return {
        "master": master,
        "services": services,
        "services_active": sum(1 for s in services if s.is_active),
        "work_days": sorted(hours),
        "photos": photos,
        "reviews_count": reviews_count,
        "reviews_avg": reviews_avg,
        "clients": await count(
            select(func.count(MasterClient.id)).where(MasterClient.master_id == master_id)
        ),
        "bookings_total": await count(
            select(func.count(Booking.id)).where(Booking.master_id == master_id)
        ),
        "bookings_week": await count(
            select(func.count(Booking.id)).where(
                Booking.master_id == master_id, Booking.created_at >= week_ago
            )
        ),
        "closures": await count(
            select(func.count()).select_from(DayClosure).where(
                DayClosure.master_id == master_id
            )
        ),
        "last_booking": last_booking,
        "last_closure": last_closure,
        "revenue": Decimal(revenue or 0),
    }


async def masters_overview(session: AsyncSession, now: datetime) -> list[dict]:
    """Список мастеров с признаком «дошёл ли до рабочего состояния»."""
    week_ago = now - timedelta(days=7)
    rows = await session.execute(
        select(
            Master,
            func.count(Booking.id).filter(Booking.created_at >= week_ago),
            func.count(Booking.id),
        )
        .outerjoin(Booking, Booking.master_id == Master.id)
        .group_by(Master.id)
        .order_by(Master.created_at.desc())
    )
    return [
        {"master": master, "week": week or 0, "total": total or 0}
        for master, week, total in rows.all()
    ]
