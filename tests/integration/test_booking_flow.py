"""Сценарий записи целиком, на живой базе.

Проверяем то, что нельзя проверить без PostgreSQL: идемпотентность, гонку
за слот и то, что занятое время исчезает из выдачи окон.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.db import repo
from app.db.enums import BookingStatus
from app.domain.errors import BookingLimit, SlotTaken, TooLate
from app.services import booking as booking_service
from app.services import onboarding

# Среда, обычный рабочий день по расписанию из пресета.
WORKDAY = date(2030, 3, 13)
NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


async def make_master(session, tg_user_id: int = 900_001):
    master = await onboarding.create_master(
        session,
        tg_user_id=tg_user_id,
        name="Анна Тестовая",
        city="Москва",
        niche_code="nails",
    )
    services = await repo.active_services(session, master.id)
    return master, services[0]


async def make_client(session, tg_user_id: int = 900_501, name: str = "Мария"):
    return await repo.upsert_client(session, tg_user_id=tg_user_id, name=name)


def at(hour: int, minute: int = 0) -> datetime:
    """Время в поясе мастера (МСК = UTC+3), переведённое в UTC."""
    return datetime(WORKDAY.year, WORKDAY.month, WORKDAY.day, hour - 3, minute, tzinfo=UTC)


async def test_working_day_offers_slots_from_the_preset_schedule(session):
    master, service = await make_master(session)
    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert len(days) == 1
    assert days[0].slots[0] == at(10, 0)


async def test_sunday_has_no_slots(session):
    master, service = await make_master(session)
    sunday = date(2030, 3, 17)
    assert sunday.weekday() == 6
    days = await booking_service.available_slots(
        session, master, service, date_from=sunday, date_to=sunday, now=NOW
    )
    assert days == []


async def test_booking_is_created_and_hides_its_slot(session):
    master, service = await make_master(session)
    client = await make_client(session)

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service, starts_at=at(15), now=NOW
    )

    assert booking.status is BookingStatus.pending
    assert booking.business_date == WORKDAY
    assert booking.total_due == service.price
    # 60 минут услуги плюс 15 буфера
    assert booking.ends_at - booking.starts_at == timedelta(minutes=75)

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert at(15) not in days[0].slots


async def test_same_idempotency_key_returns_the_same_booking(session):
    master, service = await make_master(session)
    client = await make_client(session)

    first = await booking_service.create_booking(
        session,
        master=master,
        client=client,
        service=service,
        starts_at=at(15),
        idempotency_key="tg:1:1:x",
        now=NOW,
    )
    second = await booking_service.create_booking(
        session,
        master=master,
        client=client,
        service=service,
        starts_at=at(15),
        idempotency_key="tg:1:1:x",
        now=NOW,
    )
    assert first.id == second.id


async def test_overlapping_booking_loses_the_race(session):
    """Второй клиент на то же время получает SlotTaken, а не дубль."""
    master, service = await make_master(session)
    first_client = await make_client(session, 900_501, "Мария")
    second_client = await make_client(session, 900_502, "Ольга")

    await booking_service.create_booking(
        session, master=master, client=first_client, service=service, starts_at=at(15), now=NOW
    )

    with pytest.raises(SlotTaken):
        await booking_service.create_booking(
            session,
            master=master,
            client=second_client,
            service=service,
            starts_at=at(15, 30),
            now=NOW,
        )


async def test_session_survives_a_lost_race(session):
    """После столкновения сессия должна остаться рабочей — иначе не показать
    альтернативные окна, и клиент уходит с пустого экрана."""
    master, service = await make_master(session)
    first_client = await make_client(session, 900_501)
    second_client = await make_client(session, 900_502, "Ольга")

    await booking_service.create_booking(
        session, master=master, client=first_client, service=service, starts_at=at(15), now=NOW
    )
    with pytest.raises(SlotTaken):
        await booking_service.create_booking(
            session, master=master, client=second_client, service=service,
            starts_at=at(15), now=NOW,
        )

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert days and days[0].slots


async def test_cancelled_booking_frees_the_slot_again(session):
    master, service = await make_master(session)
    client = await make_client(session)

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service, starts_at=at(15), now=NOW
    )
    await booking_service.cancel_booking(session, booking, by_client=True, now=NOW)

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert at(15) in days[0].slots


async def test_too_close_in_time_is_rejected(session):
    master, service = await make_master(session)
    client = await make_client(session)

    with pytest.raises(TooLate):
        await booking_service.create_booking(
            session,
            master=master,
            client=client,
            service=service,
            starts_at=NOW + timedelta(minutes=30),
            now=NOW,
        )


async def test_fourth_future_booking_is_refused(session):
    master, service = await make_master(session)
    client = await make_client(session)

    for hour in (10, 12, 14):
        await booking_service.create_booking(
            session, master=master, client=client, service=service,
            starts_at=at(hour), now=NOW,
        )

    with pytest.raises(BookingLimit):
        await booking_service.create_booking(
            session, master=master, client=client, service=service,
            starts_at=at(16), now=NOW,
        )


async def test_two_masters_do_not_see_each_others_slots(session):
    first_master, first_service = await make_master(session, 900_001)
    second_master, second_service = await make_master(session, 900_002)
    client = await make_client(session)

    await booking_service.create_booking(
        session, master=first_master, client=client, service=first_service,
        starts_at=at(15), now=NOW,
    )

    days = await booking_service.available_slots(
        session, second_master, second_service,
        date_from=WORKDAY, date_to=WORKDAY, now=NOW,
    )
    assert at(15) in days[0].slots


# ---------------------------------------------------------------- перенос


async def test_reschedule_moves_the_booking_and_frees_the_old_slot(session):
    master, service = await make_master(session)
    client = await make_client(session)

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service, starts_at=at(15), now=NOW
    )
    moved = await booking_service.reschedule_booking(
        session, booking, master=master, service=service, new_starts_at=at(17), now=NOW
    )

    assert moved.id != booking.id
    assert moved.starts_at == at(17)
    assert booking.status is BookingStatus.cancelled_by_client

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert at(15) in days[0].slots
    assert at(17) not in days[0].slots


async def test_reschedule_onto_overlapping_time_works(session):
    """Сдвиг на полчаса пересекается со старой записью — она не должна мешать
    сама себе, иначе клиент не может подвинуть время на чуть-чуть."""
    master, service = await make_master(session)
    client = await make_client(session)

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service, starts_at=at(15), now=NOW
    )
    moved = await booking_service.reschedule_booking(
        session, booking, master=master, service=service,
        new_starts_at=at(15, 30), now=NOW,
    )
    assert moved.starts_at == at(15, 30)


async def test_failed_reschedule_leaves_the_original_booking_alive(session):
    """Если новое время занято, старая запись обязана остаться на месте —
    иначе клиент теряет запись, ничего не получив взамен."""
    master, service = await make_master(session)
    mine = await make_client(session, 900_501, "Мария")
    other = await make_client(session, 900_502, "Ольга")

    booking = await booking_service.create_booking(
        session, master=master, client=mine, service=service, starts_at=at(11), now=NOW
    )
    await booking_service.create_booking(
        session, master=master, client=other, service=service, starts_at=at(15), now=NOW
    )

    with pytest.raises(SlotTaken):
        await booking_service.reschedule_booking(
            session, booking, master=master, service=service,
            new_starts_at=at(15), now=NOW,
        )

    assert booking.status is BookingStatus.pending
    assert booking.cancelled_at is None
    assert booking.starts_at == at(11)


async def test_reschedule_too_close_is_refused(session):
    master, service = await make_master(session)
    client = await make_client(session)

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service, starts_at=at(15), now=NOW
    )
    with pytest.raises(TooLate):
        await booking_service.reschedule_booking(
            session, booking, master=master, service=service,
            new_starts_at=NOW + timedelta(minutes=20), now=NOW,
        )
