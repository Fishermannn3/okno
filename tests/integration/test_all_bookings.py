"""Список всех будущих записей.

Тонкое место здесь одно: граница «будущего». Запись, которая уже началась,
но ещё идёт, из списка выпадать не должна — мастер смотрит в него как раз
во время работы.
"""

from datetime import UTC, date, datetime, timedelta

from app.db import repo
from app.db.enums import Actor
from app.services import booking as booking_service
from app.services import onboarding

WORKDAY = date(2030, 3, 13)
NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


def at(hour: int, minute: int = 0, day: int = 13) -> datetime:
    return datetime(2030, 3, day, hour - 3, minute, tzinfo=UTC)


async def setup(session, tg: int = 950_001):
    master = await onboarding.create_master(
        session, tg_user_id=tg, name="Анна Полная", city="Москва",
        niche_code="nails", now=NOW,
    )
    service = (await repo.active_services(session, master.id))[0]
    client = await repo.upsert_client(session, tg_user_id=tg + 500, name="Катя")
    return master, service, client


async def test_upcoming_spans_several_days_in_order(session):
    master, service, client = await setup(session)
    for day, hour in ((15, 11), (13, 12), (14, 16)):
        await booking_service.create_booking(
            session, master=master, client=client, service=service,
            starts_at=at(hour, day=day), now=NOW,
        )

    rows = await repo.upcoming_bookings(session, master.id, NOW)
    assert [b.starts_at for b in rows] == sorted(b.starts_at for b in rows)
    assert {b.business_date.day for b in rows} == {13, 14, 15}


async def test_booking_in_progress_stays_in_the_list(session):
    """Мастер открывает список посреди работы — текущая запись нужна ей там."""
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )

    middle = booking.starts_at + timedelta(minutes=30)
    rows = await repo.upcoming_bookings(session, master.id, middle)
    assert [b.id for b in rows] == [booking.id]


async def test_finished_booking_drops_out(session):
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )

    after = booking.ends_at + timedelta(minutes=1)
    assert await repo.upcoming_bookings(session, master.id, after) == []


async def test_cancelled_booking_is_not_shown(session):
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    await booking_service.cancel_by_master(session, booking, close_time=False, now=NOW)

    assert await repo.upcoming_bookings(session, master.id, NOW) == []


async def test_count_matches_what_the_limit_hides(session):
    """Счётчик считает всё, а список — только помещающееся."""
    master, service, client = await setup(session)
    # Пятерых подряд заводит мастер: клиенту дальше трёх записей нельзя.
    for hour in (10, 12, 14, 16, 18):
        await booking_service.create_booking(
            session, master=master, client=client, service=service,
            starts_at=at(hour), created_by=Actor.master, now=NOW,
        )

    shown = await repo.upcoming_bookings(session, master.id, NOW, limit=2)
    counted = await repo.count_upcoming(session, master.id, NOW)
    assert len(shown) == 2
    assert counted == 5


async def test_other_masters_bookings_never_appear(session):
    master, service, client = await setup(session)
    stranger, other_service, other_client = await setup(session, tg=950_777)
    await booking_service.create_booking(
        session, master=stranger, client=other_client, service=other_service,
        starts_at=at(12), now=NOW,
    )

    assert await repo.upcoming_bookings(session, master.id, NOW) == []
