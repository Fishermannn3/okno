"""Подписка — платная граница продукта.

Запись клиентов работает всегда: отключать её значит бить по клиентам
мастера, а они ни при чём. Выключается ровно то, за что платят.
"""

from datetime import UTC, date, datetime, timedelta

from app.config import settings
from app.db import repo
from app.services import booking as booking_service
from app.services import onboarding, subscription
from app.workers import planner

NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)
WORKDAY = date(2030, 3, 13)


def at(hour: int) -> datetime:
    return datetime(2030, 3, 13, hour - 3, tzinfo=UTC)


async def make_master(session, tg: int = 930_001):
    return await onboarding.create_master(
        session, tg_user_id=tg, name="Анна", city="Москва", niche_code="nails", now=NOW
    )


async def test_new_master_gets_a_trial_immediately(session):
    """Мастер без подписки не получает автоматику и решает, что бот сломан."""
    master = await make_master(session)
    assert subscription.is_active(master, NOW)
    assert subscription.is_trial(master)
    assert subscription.days_left(master, NOW) == settings.trial_days


async def test_expired_subscription_stops_reminders(session):
    master = await make_master(session)
    service = (await repo.active_services(session, master.id))[0]
    client = await repo.upsert_client(session, tg_user_id=930_501, name="Мария")

    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )

    master.plan_until = NOW - timedelta(days=1)
    await session.flush()

    assert await planner.plan_reminders(session, NOW) == 0


async def test_client_can_still_book_without_subscription(session):
    """Клиенты мастера ни при чём — запись обязана работать."""
    master = await make_master(session)
    service = (await repo.active_services(session, master.id))[0]
    client = await repo.upsert_client(session, tg_user_id=930_502, name="Ольга")

    master.plan_until = NOW - timedelta(days=1)
    await session.flush()

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    assert booking.id is not None

    days = await booking_service.available_slots(
        session, master, service, date_from=WORKDAY, date_to=WORKDAY, now=NOW
    )
    assert days and days[0].slots


async def test_extension_adds_to_the_remaining_time(session):
    """Оплата за неделю до конца не должна сжигать остаток."""
    master = await make_master(session)
    before = master.plan_until

    await subscription.extend(session, master, days=30, now=NOW)
    assert master.plan_until == before + timedelta(days=30)


async def test_extension_after_a_lapse_starts_from_today(session):
    master = await make_master(session)
    master.plan_until = NOW - timedelta(days=40)
    await session.flush()

    await subscription.extend(session, master, days=30, now=NOW)
    assert master.plan_until == NOW + timedelta(days=30)


async def test_warning_goes_out_three_days_before(session):
    master = await make_master(session)
    master.plan_until = NOW + timedelta(days=3)
    await session.flush()

    morning = datetime(2030, 3, 12, 5, 0, tzinfo=UTC)  # 08:00 МСК
    assert await planner.plan_subscription_notices(session, morning) == 1
    # Повтор в тот же день ничего не добавляет.
    assert await planner.plan_subscription_notices(session, morning) == 0


async def test_no_warning_when_there_is_plenty_of_time(session):
    master = await make_master(session)
    master.plan_until = NOW + timedelta(days=10)
    await session.flush()

    morning = datetime(2030, 3, 12, 5, 0, tzinfo=UTC)
    assert await planner.plan_subscription_notices(session, morning) == 0
