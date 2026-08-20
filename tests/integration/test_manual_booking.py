"""Записи из других источников: инстаграм, звонок, клиентка с порога.

Главное здесь — что бот перестаёт врать про свободное время. Второе — что
клиентка без Telegram остаётся полноценной: с карточкой, деньгами и
напоминанием, которое получает мастер вместо неё.
"""

from datetime import UTC, date, datetime

from sqlalchemy import select

from app.db import repo
from app.db.enums import BookingSource, OutboxStatus
from app.db.models import Outbox
from app.services import booking as booking_service
from app.services import onboarding, subscription
from app.workers import planner, render

WORKDAY = date(2030, 3, 13)
NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(WORKDAY.year, WORKDAY.month, WORKDAY.day, hour - 3, minute, tzinfo=UTC)


async def setup(session, tg: int = 940_001):
    master = await onboarding.create_master(
        session, tg_user_id=tg, name="Анна Занятая", city="Москва",
        niche_code="nails", now=NOW,
    )
    await subscription.extend(session, master, days=365, now=NOW)
    service = (await repo.active_services(session, master.id))[0]
    return master, service


# ---------------------------------------------------------------- призрак


async def test_ghost_client_has_no_telegram_but_is_a_real_client(session):
    master, _service = await setup(session)
    ghost = await repo.create_ghost_client(session, name="Катя", phone="+79991234567")
    await repo.upsert_link(session, master.id, ghost.id)

    assert ghost.tg_user_id is None
    rows = await repo.master_clients(session, master.id)
    assert [c.name for _link, c in rows] == ["Катя"]


async def test_ghost_is_findable_by_phone_for_later_linking(session):
    await repo.create_ghost_client(session, name="Катя", phone="+79991234567")
    found = await repo.client_by_phone(session, "+79991234567")
    assert found is not None and found.name == "Катя"


# ---------------------------------------------------------------- расписание


async def test_manual_booking_closes_the_time_for_everyone_else(session):
    """Клиентка из инстаграма занимает время так же, как любая другая."""
    master, service = await setup(session)
    ghost = await repo.create_ghost_client(session, name="Катя")

    await booking_service.create_booking(
        session, master=master, client=ghost, service=service,
        starts_at=at(12), source=BookingSource.master, now=NOW,
    )

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert at(12) not in [s for day in days for s in day.slots]


async def test_manual_booking_is_marked_as_coming_from_the_master(session):
    """Отчёт «бот заработал» не должен приписывать себе чужие заслуги."""
    master, service = await setup(session)
    ghost = await repo.create_ghost_client(session, name="Катя")

    booking = await booking_service.create_booking(
        session, master=master, client=ghost, service=service,
        starts_at=at(12), source=BookingSource.master, now=NOW,
    )
    assert booking.source is BookingSource.master


# ---------------------------------------------------------------- напоминание


async def test_master_is_reminded_about_a_client_without_telegram(session):
    master, service = await setup(session)
    ghost = await repo.create_ghost_client(session, name="Катя", phone="+79991234567")

    booking = await booking_service.create_booking(
        session, master=master, client=ghost, service=service,
        starts_at=at(15), source=BookingSource.master, now=NOW,
    )
    await planner.plan_reminders(session, NOW)

    rows = list(await session.scalars(
        select(Outbox).where(Outbox.master_id == master.id)
    ))
    assert [r.kind for r in rows] == ["reminder_offline"]
    # Уходит мастеру, а не в пустоту.
    assert rows[0].chat_id == master.tg_user_id
    assert str(booking.id) == rows[0].payload["booking_id"]


async def test_offline_reminder_names_the_client_and_her_phone(session):
    master, service = await setup(session)
    ghost = await repo.create_ghost_client(session, name="Катя", phone="+79991234567")
    await booking_service.create_booking(
        session, master=master, client=ghost, service=service,
        starts_at=at(15), source=BookingSource.master, now=NOW,
    )
    await planner.plan_reminders(session, NOW)

    entry = (await session.scalars(
        select(Outbox).where(Outbox.master_id == master.id)
    )).first()
    text, _markup = await render.render(session, entry)
    assert "Катя" in text
    assert "+79991234567" in text


async def test_planning_twice_does_not_duplicate_the_offline_reminder(session):
    master, service = await setup(session)
    ghost = await repo.create_ghost_client(session, name="Катя")
    await booking_service.create_booking(
        session, master=master, client=ghost, service=service,
        starts_at=at(15), source=BookingSource.master, now=NOW,
    )

    await planner.plan_reminders(session, NOW)
    await planner.plan_reminders(session, NOW)
    await planner.plan_reminders(session, NOW)

    rows = list(await session.scalars(
        select(Outbox).where(Outbox.master_id == master.id)
    ))
    assert len(rows) == 1


async def test_cancelling_the_booking_cancels_the_offline_reminder(session):
    master, service = await setup(session)
    ghost = await repo.create_ghost_client(session, name="Катя")
    booking = await booking_service.create_booking(
        session, master=master, client=ghost, service=service,
        starts_at=at(15), source=BookingSource.master, now=NOW,
    )
    await planner.plan_reminders(session, NOW)
    await booking_service.cancel_by_master(session, booking, close_time=False, now=NOW)
    await planner.cancel_reminders(session, booking.id)

    rows = list(await session.scalars(
        select(Outbox).where(Outbox.master_id == master.id)
    ))
    assert all(r.status is OutboxStatus.cancelled for r in rows)
