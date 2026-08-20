"""Персональная длительность записи.

Прайс знает средний маникюр, но одной клиентке нужен час, а другой три.
Здесь проверяется, что мастер может это назначить, что расписание сразу
закрывается на всё это время и что растянуть запись поверх следующей
клиентки нельзя.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.db import repo
from app.db.enums import BookingStatus
from app.domain.errors import SlotTaken
from app.domain.slots import BUFFER_LADDER, DURATION_LADDER, fitting
from app.services import booking as booking_service
from app.services import onboarding

WORKDAY = date(2030, 3, 13)
NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(WORKDAY.year, WORKDAY.month, WORKDAY.day, hour - 3, minute, tzinfo=UTC)


async def setup(session, tg: int = 930_001):
    master = await onboarding.create_master(
        session, tg_user_id=tg, name="Анна Долгая", city="Москва",
        niche_code="nails", now=NOW,
    )
    service = (await repo.active_services(session, master.id))[0]
    client = await repo.upsert_client(session, tg_user_id=tg + 500, name="Катя")
    return master, service, client


# ---------------------------------------------------------------- лесенка


def test_ladder_offers_only_what_fits():
    assert fitting(DURATION_LADDER, current=90, room=120) == [30, 60, 90, 120]


def test_current_value_survives_even_when_it_no_longer_fits():
    """Услуга могла удлиниться после записи. Прятать от мастера её же
    собственное число нельзя — иначе кнопки врут о том, что стоит сейчас."""
    assert 150 in fitting(DURATION_LADDER, current=150, room=60)


def test_buffer_ladder_allows_no_pause_at_all():
    assert fitting(BUFFER_LADDER, current=0, room=240)[0] == 0


# ---------------------------------------------------------------- запись


async def test_new_booking_remembers_the_price_list_numbers(session):
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    assert booking.duration_min == service.duration_min
    assert booking.buffer_min == service.buffer_min


async def test_master_stretches_the_booking_to_three_hours(session):
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )

    await booking_service.set_duration(session, booking, duration_min=180, buffer_min=15)

    assert booking.duration_min == 180
    assert booking.ends_at == booking.starts_at + timedelta(minutes=195)


async def test_stretched_time_disappears_from_the_free_slots(session):
    """Главное обещание: назначил три часа — записаться внутрь нельзя."""
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    await booking_service.set_duration(session, booking, duration_min=180, buffer_min=0)

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    slots = [s for day in days for s in day.slots]
    assert at(13) not in slots
    assert at(14, 30) not in slots
    assert at(15) in slots


async def test_cannot_stretch_over_the_next_client(session):
    master, service, client = await setup(session)
    other = await repo.upsert_client(session, tg_user_id=930_777, name="Оля")

    first = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    await booking_service.create_booking(
        session, master=master, client=other, service=service,
        starts_at=at(15), now=NOW,
    )

    with pytest.raises(SlotTaken):
        await booking_service.set_duration(session, first, duration_min=300)


async def test_session_survives_a_refused_stretch(session):
    """Отказ не должен ронять сессию: мастер сразу нажмёт другую кнопку."""
    master, service, client = await setup(session)
    other = await repo.upsert_client(session, tg_user_id=930_778, name="Оля")

    first = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    await booking_service.create_booking(
        session, master=master, client=other, service=service,
        starts_at=at(15), now=NOW,
    )

    with pytest.raises(SlotTaken):
        await booking_service.set_duration(session, first, duration_min=300)

    await booking_service.set_duration(session, first, duration_min=150)
    assert first.duration_min == 150


# ---------------------------------------------------------------- сколько влезает


async def test_room_stops_at_the_next_booking(session):
    master, service, client = await setup(session)
    other = await repo.upsert_client(session, tg_user_id=930_779, name="Оля")

    first = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    await booking_service.create_booking(
        session, master=master, client=other, service=service,
        starts_at=at(15), now=NOW,
    )

    assert await booking_service.room_for(session, first) == 180


async def test_room_is_generous_when_the_day_is_empty(session):
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    assert await booking_service.room_for(session, booking) == booking_service.MAX_ROOM_MIN


# ---------------------------------------------------------------- перенос


async def test_reschedule_keeps_the_personal_duration(session):
    """Трёхчасовая Катя, сдвинутая на час, не должна стать полуторачасовой."""
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )
    await booking_service.set_duration(session, booking, duration_min=180, buffer_min=15)

    moved = await booking_service.reschedule_booking(
        session, booking, master=master, service=service,
        new_starts_at=at(13), now=NOW,
    )

    assert moved.duration_min == 180
    assert moved.buffer_min == 15
    assert moved.ends_at == moved.starts_at + timedelta(minutes=195)


# ---------------------------------------------------------------- отмена мастером


async def test_cancel_because_client_wont_come_frees_the_time(session):
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )

    await booking_service.cancel_by_master(session, booking, close_time=False, now=NOW)

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert at(12) in [s for day in days for s in day.slots]


async def test_cancel_because_master_cannot_closes_the_time(session):
    """Заболела — значит не освободилась. Пускать туда другую нельзя."""
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )

    await booking_service.cancel_by_master(session, booking, close_time=True, now=NOW)

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert at(12) not in [s for day in days for s in day.slots]


async def test_cancel_by_master_is_marked_as_such(session):
    """Отмену мастера и отмену клиентки нельзя путать в отчётах."""
    master, service, client = await setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(12), now=NOW,
    )

    await booking_service.cancel_by_master(session, booking, close_time=False, now=NOW)
    assert booking.status is BookingStatus.cancelled_by_master
