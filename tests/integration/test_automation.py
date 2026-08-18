"""Автоматизация на живой базе: напоминания, лист ожидания, реактивация.

Здесь проверяется главное обещание очереди: повторный запуск планировщика
не создаёт вторых сообщений. Напоминание, пришедшее дважды в семь утра,
стоит мастеру клиента.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.db import repo
from app.db.enums import OutboxStatus, PaymentMethod, WaitlistStatus
from app.db.models import Outbox
from app.services import booking as booking_service
from app.services import money as money_service
from app.services import onboarding, subscription
from app.services import waitlist as waitlist_service
from app.workers import planner, render

MSK = ZoneInfo("Europe/Moscow")
WORKDAY = date(2030, 3, 13)
NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2030, 3, 13, hour - 3, minute, tzinfo=UTC)


async def make_setup(session, tg: int = 920_001):
    master = await onboarding.create_master(
        session, tg_user_id=tg, name="Анна Авто", city="Москва",
        niche_code="nails", now=NOW,
    )
    # Платящий мастер: автоматика работает только по действующей подписке.
    await subscription.extend(session, master, days=365, now=NOW)
    service = (await repo.active_services(session, master.id))[0]
    client = await repo.upsert_client(session, tg_user_id=tg + 500, name="Мария Клиент")
    await repo.upsert_link(session, master.id, client.id)
    return master, service, client


async def outbox_rows(session, master_id: int, kind: str | None = None):
    query = select(Outbox).where(Outbox.master_id == master_id)
    if kind:
        query = query.where(Outbox.kind == kind)
    return list(await session.scalars(query.order_by(Outbox.id)))


# ---------------------------------------------------------------- напоминания


async def test_reminders_are_planned_for_both_offsets(session):
    master, service, client = await make_setup(session)
    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )

    await planner.plan_reminders(session, NOW)
    rows = await outbox_rows(session, master.id)
    kinds = {row.kind for row in rows}
    assert kinds == {"reminder_24h", "reminder_2h"}


async def test_planning_twice_does_not_duplicate(session):
    """Ключ защиты от дублей — единственное, что спасает при перезапуске."""
    master, service, client = await make_setup(session)
    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )

    await planner.plan_reminders(session, NOW)
    await planner.plan_reminders(session, NOW)
    await planner.plan_reminders(session, NOW)

    total = await session.scalar(
        select(func.count(Outbox.id)).where(Outbox.master_id == master.id)
    )
    assert total == 2


async def test_reminder_is_scheduled_at_the_right_moment(session):
    master, service, client = await make_setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await planner.plan_reminders(session, NOW)

    rows = {r.kind: r for r in await outbox_rows(session, master.id)}
    assert rows["reminder_24h"].scheduled_at == booking.starts_at - timedelta(hours=24)
    assert rows["reminder_2h"].scheduled_at == booking.starts_at - timedelta(hours=2)


async def test_late_booking_gets_only_the_two_hour_reminder(session):
    """Записались за три часа — «завтра в 15:00» слать уже поздно и глупо."""
    master, service, client = await make_setup(session)
    late_now = at(15) - timedelta(hours=3)
    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=late_now,
    )
    await planner.plan_reminders(session, late_now)

    kinds = {row.kind for row in await outbox_rows(session, master.id)}
    assert kinds == {"reminder_2h"}


async def test_cancelling_booking_cancels_its_reminders(session):
    master, service, client = await make_setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await planner.plan_reminders(session, NOW)
    await booking_service.cancel_booking(session, booking, by_client=True, now=NOW)
    await planner.cancel_reminders(session, booking.id)

    rows = await outbox_rows(session, master.id)
    assert all(row.status is OutboxStatus.cancelled for row in rows)


async def test_reminder_for_cancelled_booking_renders_to_nothing(session):
    """Даже если задача осталась, отправлять её нельзя."""
    master, service, client = await make_setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await planner.plan_reminders(session, NOW)
    entry = (await outbox_rows(session, master.id))[0]

    assert await render.render(session, entry) is not None
    await booking_service.cancel_booking(session, booking, by_client=True, now=NOW)
    assert await render.render(session, entry) is None


# ---------------------------------------------------------------- лист ожидания


async def test_waitlist_offer_goes_to_the_person_who_waited(session):
    master, service, client = await make_setup(session)
    waiting = await repo.upsert_client(session, tg_user_id=920_777, name="Ольга")
    await repo.upsert_link(session, master.id, waiting.id)

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await waitlist_service.join(
        session,
        master=master,
        client_id=waiting.id,
        service=service,
        date_from=WORKDAY,
        date_to=WORKDAY,
    )

    candidates = await waitlist_service.candidates_for(
        session,
        master=master,
        starts_at=booking.starts_at,
        duration_min=75,
        tz=MSK,
    )
    assert [c.client_id for c in candidates] == [waiting.id]

    offers = await waitlist_service.make_offers(
        session, candidates, starts_at=booking.starts_at, now=NOW
    )
    assert len(offers) == 1
    assert offers[0].entry.status is WaitlistStatus.offered


async def test_preferred_hours_filter_candidates(session):
    master, service, client = await make_setup(session)
    waiting = await repo.upsert_client(session, tg_user_id=920_778, name="Вечерняя")
    await waitlist_service.join(
        session,
        master=master,
        client_id=waiting.id,
        service=service,
        date_from=WORKDAY,
        date_to=WORKDAY,
        hour_from=18,
    )

    morning = await waitlist_service.candidates_for(
        session, master=master, starts_at=at(11), duration_min=75, tz=MSK
    )
    evening = await waitlist_service.candidates_for(
        session, master=master, starts_at=at(19), duration_min=75, tz=MSK
    )
    assert morning == []
    assert [c.client_id for c in evening] == [waiting.id]


async def test_expired_offer_returns_to_the_queue(session):
    """Не ответил вовремя — остаёшься в листе, а не выбываешь из него."""
    master, service, client = await make_setup(session)
    waiting = await repo.upsert_client(session, tg_user_id=920_779, name="Медленная")
    entry = await waitlist_service.join(
        session,
        master=master,
        client_id=waiting.id,
        service=service,
        date_from=WORKDAY,
        date_to=WORKDAY,
    )
    await waitlist_service.make_offers(session, [entry], starts_at=at(15), now=NOW)

    released = await waitlist_service.expire_offers(session, NOW + timedelta(hours=1))
    assert [e.id for e in released] == [entry.id]
    assert entry.status is WaitlistStatus.active
    assert entry.offered_slot_start is None


def test_burning_slot_gets_a_wider_wave():
    """До окна меньше шести часов — зовём всех сразу, ждать волнами некогда."""
    now = datetime(2030, 3, 13, 9, tzinfo=UTC)
    calm_size, calm_ttl = waitlist_service.wave_params(now + timedelta(hours=30), now)
    burn_size, burn_ttl = waitlist_service.wave_params(now + timedelta(hours=2), now)

    assert calm_size == waitlist_service.WAVE_SIZE
    assert burn_size > calm_size
    assert burn_ttl > calm_ttl


async def test_service_longer_than_the_slot_is_not_offered(session):
    master, service, client = await make_setup(session)
    services = await repo.active_services(session, master.id)
    long_service = next(s for s in services if s.duration_min > service.duration_min)

    waiting = await repo.upsert_client(session, tg_user_id=920_780, name="Наращивание")
    await waitlist_service.join(
        session,
        master=master,
        client_id=waiting.id,
        service=long_service,
        date_from=WORKDAY,
        date_to=WORKDAY,
    )

    candidates = await waitlist_service.candidates_for(
        session, master=master, starts_at=at(15), duration_min=75, tz=MSK
    )
    assert candidates == []


# ---------------------------------------------------------------- реактивация


async def test_client_past_cycle_is_invited_back(session):
    master, service, client = await make_setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await money_service.close_day(
        session,
        master=master,
        business_date=WORKDAY,
        attended={booking.id},
        method=PaymentMethod.transfer,
        now=at(20),
    )

    # Прошёл цикл услуги (24 дня) — пора звать.
    later = at(15) + timedelta(days=25)
    planned = await planner.plan_reactivation(session, _at_hour(later, 11))
    assert planned == 1

    rows = await outbox_rows(session, master.id, "reactivation")
    assert len(rows) == 1
    assert rows[0].is_marketing is True


async def test_client_with_a_future_booking_is_left_alone(session):
    master, service, client = await make_setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await money_service.close_day(
        session,
        master=master,
        business_date=WORKDAY,
        attended={booking.id},
        method=PaymentMethod.transfer,
        now=at(20),
    )

    later = at(15) + timedelta(days=25)
    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=later + timedelta(days=2), now=later,
    )

    planned = await planner.plan_reactivation(session, _at_hour(later, 11))
    assert planned == 0


async def test_reactivation_runs_only_at_eleven_local(session):
    master, service, client = await make_setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await money_service.close_day(
        session, master=master, business_date=WORKDAY,
        attended={booking.id}, method=PaymentMethod.transfer, now=at(20),
    )

    later = at(15) + timedelta(days=25)
    assert await planner.plan_reactivation(session, _at_hour(later, 9)) == 0
    assert await planner.plan_reactivation(session, _at_hour(later, 11)) == 1


async def test_visit_updates_client_statistics(session):
    """На этих цифрах держится вся реактивация."""
    master, service, client = await make_setup(session)
    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await money_service.close_day(
        session, master=master, business_date=WORKDAY,
        attended={booking.id}, method=PaymentMethod.transfer, now=at(20),
    )

    link = await repo.link_of(session, master.id, client.id)
    assert link.visits_count == 1
    assert link.last_visit_at == booking.starts_at
    assert link.lifetime_revenue == booking.total_due


async def test_no_show_is_counted_against_the_client(session):
    master, service, client = await make_setup(session)
    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )
    await money_service.close_day(
        session, master=master, business_date=WORKDAY,
        attended=set(), method=PaymentMethod.transfer, now=at(20),
    )

    link = await repo.link_of(session, master.id, client.id)
    assert link.no_show_count == 1
    assert link.visits_count == 0


# ---------------------------------------------------------------- сводка мастеру


async def test_morning_summary_is_planned_once_per_day(session):
    master, service, client = await make_setup(session)
    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=at(15), now=NOW,
    )

    morning = _at_hour(at(15), 8)
    assert await planner.plan_morning(session, morning) == 1
    assert await planner.plan_morning(session, morning) == 0

    rows = await outbox_rows(session, master.id, "master_morning")
    assert len(rows) == 1
    rendered = await render.render(session, rows[0])
    assert rendered is not None
    assert "Мария" in rendered[0]


def _at_hour(moment: datetime, hour: int) -> datetime:
    """Тот же день, но заданный час по времени мастера."""
    local = moment.astimezone(MSK).replace(hour=hour, minute=0, second=0, microsecond=0)
    return local.astimezone(UTC)
