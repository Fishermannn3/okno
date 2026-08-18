"""Деньги на живой базе: закрытие дня, оплаты, план-факт.

Главное, что проверяем — цифры сходятся. Сумма оплат равна выручке в отчёте
до копейки, иначе мастер перестаёт доверять экрану на второй неделе.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.db import repo
from app.db.enums import BookingStatus, PaymentMethod
from app.db.models import Payment
from app.services import booking as booking_service
from app.services import money as money_service
from app.services import onboarding

WORKDAY = date(2030, 3, 13)  # среда
NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)
AFTER = datetime(2030, 3, 13, 20, 0, tzinfo=UTC)


async def setup(session, clients: int = 3):
    master = await onboarding.create_master(
        session, tg_user_id=910_001, name="Анна Денежная", city="Москва", niche_code="nails"
    )
    service = (await repo.active_services(session, master.id))[0]
    made = []
    for index in range(clients):
        client = await repo.upsert_client(
            session, tg_user_id=910_100 + index, name=f"Клиент {index}"
        )
        booking = await booking_service.create_booking(
            session,
            master=master,
            client=client,
            service=service,
            starts_at=datetime(2030, 3, 13, 7 + index * 2, tzinfo=UTC),
            now=NOW,
        )
        made.append(booking)
    return master, service, made


async def test_closing_day_records_visits_payments_and_no_shows(session):
    master, service, bookings = await setup(session)
    attended = {bookings[0].id, bookings[1].id}

    result = await money_service.close_day(
        session,
        master=master,
        business_date=WORKDAY,
        attended=attended,
        method=PaymentMethod.transfer,
        now=AFTER,
    )

    assert result.visits == 2
    assert result.no_shows == 1
    assert result.revenue == Decimal(service.price) * 2
    assert bookings[0].status is BookingStatus.completed
    assert bookings[2].status is BookingStatus.no_show


async def test_payments_sum_matches_the_reported_revenue(session):
    """Выручка в отчёте обязана совпадать с журналом оплат до копейки."""
    master, service, bookings = await setup(session)
    await money_service.close_day(
        session,
        master=master,
        business_date=WORKDAY,
        attended={b.id for b in bookings},
        method=PaymentMethod.cash,
        now=AFTER,
    )

    ledger = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount * Payment.direction), 0)).where(
            Payment.master_id == master.id
        )
    )
    pf = await money_service.plan_fact(session, master, today=WORKDAY)
    assert Decimal(ledger) == pf.fact
    assert pf.fact == Decimal(service.price) * 3


async def test_unpaid_visits_are_counted_separately(session):
    """«Не оплачено» — визит состоялся, денег нет. Это долг, а не выручка."""
    master, service, bookings = await setup(session)
    result = await money_service.close_day(
        session,
        master=master,
        business_date=WORKDAY,
        attended={bookings[0].id},
        method=None,
        now=AFTER,
    )
    assert result.revenue == Decimal(0)
    assert result.unpaid == Decimal(service.price)

    pf = await money_service.plan_fact(session, master, today=WORKDAY)
    assert pf.fact == Decimal(0)
    assert pf.unpaid == Decimal(service.price)


async def test_plan_fact_counts_future_bookings_as_contracted(session):
    master, service, bookings = await setup(session)
    pf = await money_service.plan_fact(session, master, today=date(2030, 3, 1))

    # Ничего не закрыто, но три записи месяца уже стоят в расписании.
    assert pf.fact == Decimal(0)
    assert pf.booked == Decimal(service.price) * 3


async def test_forecast_does_not_double_count_booked_revenue(session):
    """Темп считается только по коротким записям, иначе законтрактованное
    попадёт в прогноз дважды."""
    master, service, bookings = await setup(session)
    await money_service.close_day(
        session,
        master=master,
        business_date=WORKDAY,
        attended={b.id for b in bookings},
        method=PaymentMethod.transfer,
        now=AFTER,
    )
    pf = await money_service.plan_fact(session, master, today=WORKDAY)

    # Всё уже получено, будущего в месяце нет — прогноз не может быть меньше факта
    # и не должен раздуваться сверх разумного.
    assert pf.booked == Decimal(0)
    assert pf.forecast >= pf.fact


async def test_plan_is_stored_and_read_back(session):
    master, _, _ = await setup(session, clients=0)
    await money_service.set_plan(session, master, date(2030, 3, 1), Decimal("110000"))

    pf = await money_service.plan_fact(session, master, today=WORKDAY)
    assert pf.target == Decimal("110000")
    assert pf.status == "behind"
    assert pf.slots_needed >= 0


async def test_suggested_plan_is_a_round_number(session):
    master, _, _ = await setup(session, clients=0)
    suggested = await money_service.suggest_plan(session, master, WORKDAY)
    assert suggested % money_service.PLAN_ROUNDING == 0
    assert suggested > 0


async def test_revenue_by_source_feeds_the_bot_earned_report(session):
    master, service, bookings = await setup(session)
    await money_service.close_day(
        session,
        master=master,
        business_date=WORKDAY,
        attended={b.id for b in bookings},
        method=PaymentMethod.transfer,
        now=AFTER,
    )
    rows = await money_service.revenue_by_source(
        session, master, date(2030, 3, 1), date(2030, 3, 31)
    )
    assert rows
    sources = {str(source): total for source, _, total in rows}
    assert sources["direct"] == Decimal(service.price) * 3


async def test_unreachable_gap_is_reported_as_such(session):
    """«Заполните 76 окон за 11 дней» — подсказка, которая врёт."""
    master, service, bookings = await setup(session)
    await money_service.close_day(
        session, master=master, business_date=WORKDAY,
        attended={b.id for b in bookings}, method=PaymentMethod.transfer, now=AFTER,
    )
    await money_service.set_plan(session, master, date(2030, 3, 1), Decimal("900000"))

    pf = await money_service.plan_fact(session, master, today=date(2030, 3, 28))
    assert pf.gap > 0
    assert pf.avg_check > 0
    assert pf.reachable is False


async def test_without_history_we_do_not_scare_the_master(session):
    """Средний чек неизвестен — судить о достижимости не из чего."""
    master, _, _ = await setup(session, clients=0)
    await money_service.set_plan(session, master, date(2030, 3, 1), Decimal("500000"))

    pf = await money_service.plan_fact(session, master, today=date(2030, 3, 28))
    assert pf.avg_check == Decimal(0)
    assert pf.reachable is True


async def test_realistic_gap_stays_reachable(session):
    master, service, bookings = await setup(session)
    await money_service.close_day(
        session, master=master, business_date=WORKDAY,
        attended={b.id for b in bookings}, method=PaymentMethod.transfer, now=AFTER,
    )
    await money_service.set_plan(session, master, date(2030, 3, 1), Decimal("12000"))

    pf = await money_service.plan_fact(session, master, today=WORKDAY)
    assert pf.reachable is True
