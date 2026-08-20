"""Итог за произвольный отрезок.

Главное, что здесь проверяется: цифра не врёт. Отменённые записи не попадают
в выручку, чужие мастера — тем более, а незакрытые дни видны отдельной
строкой, чтобы мастер не гадала, почему сумма меньше ожидаемой.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from app.db import repo
from app.db.enums import Actor, PaymentMethod
from app.services import booking as booking_service
from app.services import money as money_service
from app.services import onboarding, subscription

WEEK_START = date(2030, 3, 11)
NOW = datetime(2030, 3, 10, 9, 0, tzinfo=UTC)


def at(hour: int, day: int) -> datetime:
    return datetime(2030, 3, day, hour - 3, 0, tzinfo=UTC)


async def setup(session, tg: int = 980_001):
    master = await onboarding.create_master(
        session, tg_user_id=tg, name="Анна Отчётная", city="Москва",
        niche_code="nails", now=NOW,
    )
    await subscription.extend(session, master, days=365, now=NOW)
    service = (await repo.active_services(session, master.id))[0]
    return master, service


async def book(session, master, service, *, day, hour, tg):
    client = await repo.upsert_client(session, tg_user_id=tg, name=f"К{tg}")
    await repo.upsert_link(session, master.id, client.id)
    return await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(hour, day), created_by=Actor.master, now=NOW,
    )


async def test_empty_period_reports_no_visits(session):
    master, _ = await setup(session)
    summary = await money_service.period_summary(
        session, master, date(2030, 3, 11), date(2030, 3, 17)
    )
    assert summary.visits == 0
    assert summary.revenue == 0


async def test_closed_day_lands_in_the_period(session):
    master, service = await setup(session)
    first = await book(session, master, service, day=11, hour=10, tg=980_101)
    second = await book(session, master, service, day=12, hour=12, tg=980_102)

    for booking, day in ((first, date(2030, 3, 11)), (second, date(2030, 3, 12))):
        await money_service.close_day(
            session, master=master, business_date=day,
            attended={booking.id}, method=PaymentMethod.cash, now=NOW,
        )

    summary = await money_service.period_summary(
        session, master, date(2030, 3, 11), date(2030, 3, 17)
    )
    assert summary.visits == 2
    assert summary.revenue == Decimal(first.total_due) + Decimal(second.total_due)
    assert summary.days_closed == 2


async def test_no_show_does_not_count_as_revenue(session):
    master, service = await setup(session)
    came = await book(session, master, service, day=11, hour=10, tg=980_201)
    await book(session, master, service, day=11, hour=12, tg=980_202)

    await money_service.close_day(
        session, master=master, business_date=date(2030, 3, 11),
        attended={came.id}, method=PaymentMethod.cash, now=NOW,
    )

    summary = await money_service.period_summary(
        session, master, date(2030, 3, 11), date(2030, 3, 11)
    )
    assert summary.visits == 1
    assert summary.no_shows == 1
    assert summary.revenue == Decimal(came.total_due)


async def test_cancelled_booking_is_counted_separately(session):
    master, service = await setup(session)
    booking = await book(session, master, service, day=11, hour=10, tg=980_301)
    await booking_service.cancel_by_master(
        session, booking, close_time=False, now=NOW
    )

    summary = await money_service.period_summary(
        session, master, date(2030, 3, 11), date(2030, 3, 11)
    )
    assert summary.cancelled == 1
    assert summary.visits == 0
    assert summary.revenue == 0


async def test_unpaid_visit_shows_up_as_a_debt(session):
    """Закрыли день без оплаты — выручка есть, денег нет. Разницу видно."""
    master, service = await setup(session)
    booking = await book(session, master, service, day=11, hour=10, tg=980_401)
    await money_service.close_day(
        session, master=master, business_date=date(2030, 3, 11),
        attended={booking.id}, method=None, now=NOW,
    )

    summary = await money_service.period_summary(
        session, master, date(2030, 3, 11), date(2030, 3, 11)
    )
    assert summary.revenue == Decimal(booking.total_due)
    assert summary.paid == 0
    assert summary.unpaid == Decimal(booking.total_due)


async def test_average_and_daily_are_derived_from_the_span(session):
    master, service = await setup(session)
    one = await book(session, master, service, day=11, hour=10, tg=980_501)
    two = await book(session, master, service, day=12, hour=10, tg=980_502)
    for booking, day in ((one, date(2030, 3, 11)), (two, date(2030, 3, 12))):
        await money_service.close_day(
            session, master=master, business_date=day,
            attended={booking.id}, method=PaymentMethod.cash, now=NOW,
        )

    summary = await money_service.period_summary(
        session, master, date(2030, 3, 11), date(2030, 3, 12)
    )
    assert summary.average == summary.revenue / 2
    assert summary.per_day == summary.revenue / 2


async def test_another_masters_money_never_leaks_in(session):
    master, service = await setup(session)
    stranger, other_service = await setup(session, tg=980_777)
    booking = await book(
        session, stranger, other_service, day=11, hour=10, tg=980_888
    )
    await money_service.close_day(
        session, master=stranger, business_date=date(2030, 3, 11),
        attended={booking.id}, method=PaymentMethod.cash, now=NOW,
    )

    summary = await money_service.period_summary(
        session, master, date(2030, 3, 11), date(2030, 3, 11)
    )
    assert summary.revenue == 0
    assert summary.visits == 0
