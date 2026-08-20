"""Планировщик: кладёт задачи в очередь.

Все задачи ставятся с ключом защиты от дублей, поэтому планировщик можно
запускать сколько угодно раз — повтор просто ничего не сделает. Это и есть
причина, по которой перезапуск процесса не приводит к двойным напоминаниям.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repo
from app.db.enums import BLOCKING_STATUSES, BookingStatus
from app.db.models import Booking, Client, Master, MasterClient, Outbox, Service
from app.domain import fmt
from app.logging_setup import get_logger
from app.services import outbox

log = get_logger(__name__)

#: Виды напоминаний по записи. Ключ в очереди — «rem:<id>:<вид>».
REMINDER_KINDS = ("reminder_24h", "reminder_2h", "reminder_offline")
REMIND_24H = timedelta(hours=24)
REMIND_2H = timedelta(hours=2)
#: Опоздавшее напоминание не шлём: «завтра в 15:00» в день визита выглядит глупо.
LATE_TOLERANCE = timedelta(minutes=15)
#: Насколько вперёд раскладываем напоминания.
PLAN_HORIZON = timedelta(days=60)

MORNING_HOUR = 8
REACTIVATION_HOUR = 11
REVIEW_DELAY = timedelta(hours=2)

REACTIVATION_COOLDOWN_DAYS = 14
DORMANT_DAYS = 90
CYCLE_SLACK_DAYS = 2
SUBSCRIPTION_WARN_DAYS = 3


async def plan_all(session: AsyncSession, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    return {
        "reminders": await plan_reminders(session, now),
        "reviews": await plan_reviews(session, now),
        "morning": await plan_morning(session, now),
        "reactivation": await plan_reactivation(session, now),
        "subscription": await plan_subscription_notices(session, now),
    }


# ---------------------------------------------------------------- напоминания


async def _clients_of(session: AsyncSession, bookings: list[Booking]) -> dict:
    """Все клиенты разом: по одному запросу на запись — это цикл в цикле."""
    ids = {b.client_id for b in bookings}
    rows = await session.scalars(select(Client).where(Client.id.in_(ids)))
    return {c.id: c for c in rows}


async def _already_planned(session: AsyncSession, bookings: list[Booking]) -> set[str]:
    """Ключи напоминаний, которые уже стоят в очереди.

    Спрашиваем точными ключами, а не поиском по началу строки: по уникальному
    индексу это попадание, по LIKE — перебор всей очереди.
    """
    keys = [f"rem:{b.id.hex}:{kind}" for b in bookings for kind in REMINDER_KINDS]
    rows = await session.scalars(
        select(Outbox.dedup_key).where(Outbox.dedup_key.in_(keys))
    )
    return set(rows)


async def plan_reminders(session: AsyncSession, now: datetime) -> int:
    """Ставит напоминания за сутки и за два часа для всех будущих записей.

    Горизонт широкий намеренно: задача ложится в очередь сразу при создании
    записи, а отправится по своему scheduled_at. Узкое окно означало бы,
    что напоминание зависит от того, поймал ли его цикл в нужную минуту.
    """
    horizon = now + PLAN_HORIZON
    bookings = list(
        await session.scalars(
            select(Booking).where(
                Booking.status.in_(BLOCKING_STATUSES),
                Booking.starts_at > now,
                Booking.starts_at <= horizon,
            )
        )
    )
    if not bookings:
        return 0

    paid = {m.id: m for m in await _active_masters(session, now)}
    clients = await _clients_of(session, bookings)

    # Цикл заходит сюда каждые полминуты, а напоминания у большинства записей
    # давно стоят. Без этой проверки каждый заход пытался бы вставить их
    # заново: точка сохранения, вставка, откат — три обращения на пустом
    # месте. Уникальный ключ в базе всё равно остаётся последним арбитром.
    done = await _already_planned(session, bookings)

    planned = 0
    for booking in bookings:
        master = paid.get(booking.master_id)
        if master is None:
            continue
        client = clients.get(booking.client_id)
        if client is None:
            continue

        # Клиентки нет в Telegram или она закрыла бота: напомнить ей нечем.
        # Молчать в этом случае — худший вариант: мастер уверена, что бот
        # напомнил, и теряет клиента. Пишем ей, чтобы позвонила сама.
        if client.tg_user_id is None or client.is_bot_blocked:
            when = booking.starts_at - REMIND_24H
            key = f"rem:{booking.id.hex}:reminder_offline"
            if key not in done and now - LATE_TOLERANCE <= when <= booking.starts_at:
                created = await outbox.enqueue(
                    session,
                    chat_id=master.tg_user_id,
                    kind="reminder_offline",
                    dedup_key=key,
                    scheduled_at=max(when, now),
                    payload={"booking_id": str(booking.id)},
                    master_id=booking.master_id,
                    client_id=booking.client_id,
                )
                planned += 1 if created else 0
            continue

        for kind, offset in (("reminder_24h", REMIND_24H), ("reminder_2h", REMIND_2H)):
            when = booking.starts_at - offset
            key = f"rem:{booking.id.hex}:{kind}"
            if key in done:
                continue
            if when < now - LATE_TOLERANCE or when > booking.starts_at:
                continue
            created = await outbox.enqueue(
                session,
                chat_id=client.tg_user_id,
                kind=kind,
                dedup_key=key,
                scheduled_at=max(when, now),
                payload={"booking_id": str(booking.id)},
                master_id=booking.master_id,
                client_id=booking.client_id,
            )
            planned += 1 if created else 0
    return planned


async def cancel_reminders(session: AsyncSession, booking_id) -> int:
    """Отменённой записи напоминания не нужны."""
    return await outbox.cancel(session, f"rem:{booking_id.hex}")


# ---------------------------------------------------------------- отзывы


async def plan_reviews(session: AsyncSession, now: datetime) -> int:
    """Просьба оценить визит уходит через два часа после его конца."""
    bookings = list(
        await session.scalars(
            select(Booking).where(
                Booking.status == BookingStatus.completed,
                Booking.ends_at <= now - REVIEW_DELAY,
                Booking.ends_at >= now - timedelta(days=2),
            )
        )
    )
    if not bookings:
        return 0

    clients = await _clients_of(session, bookings)
    # Два дня записей крутятся здесь каждые полминуты, и просьба у каждой уже
    # отправлена. Спрашиваем разом, что стоит, вместо попытки вставить заново.
    keys = [f"review:{b.id.hex}" for b in bookings]
    done = set(
        await session.scalars(
            select(Outbox.dedup_key).where(Outbox.dedup_key.in_(keys))
        )
    )

    planned = 0
    for booking in bookings:
        key = f"review:{booking.id.hex}"
        if key in done:
            continue
        client = clients.get(booking.client_id)
        if client is None or client.tg_user_id is None or client.is_bot_blocked:
            continue
        created = await outbox.enqueue(
            session,
            chat_id=client.tg_user_id,
            kind="review_ask",
            dedup_key=key,
            scheduled_at=now,
            payload={"booking_id": str(booking.id)},
            master_id=booking.master_id,
            client_id=booking.client_id,
        )
        planned += 1 if created else 0
    return planned


# ---------------------------------------------------------------- сводка мастеру


async def plan_morning(session: AsyncSession, now: datetime) -> int:
    planned = 0
    for master in await _active_masters(session, now):
        tz = ZoneInfo(master.tz)
        local = now.astimezone(tz)
        if local.hour != MORNING_HOUR:
            continue
        created = await outbox.enqueue(
            session,
            chat_id=master.tg_user_id,
            kind="master_morning",
            dedup_key=f"morning:{master.id}:{local.date()}",
            scheduled_at=now,
            payload={"master_id": master.id, "day": fmt.epoch_day(local.date())},
            master_id=master.id,
        )
        planned += 1 if created else 0
    return planned


# ---------------------------------------------------------------- подписка


async def plan_subscription_notices(session: AsyncSession, now: datetime) -> int:
    """Предупреждение за три дня и сообщение в день окончания.

    Шлём в рабочее время мастера: письмо в три ночи о деньгах — плохой способ
    начать разговор об оплате.
    """
    rows = await session.scalars(
        select(Master).where(Master.is_active.is_(True), Master.plan_until.isnot(None))
    )

    planned = 0
    for master in rows:
        tz = ZoneInfo(master.tz)
        local = now.astimezone(tz)
        if local.hour != MORNING_HOUR:
            continue

        left = (master.plan_until - now).days
        if left == SUBSCRIPTION_WARN_DAYS:
            kind = "sub_warn"
        elif -1 <= left < 0:
            kind = "sub_ended"
        else:
            continue

        created = await outbox.enqueue(
            session,
            chat_id=master.tg_user_id,
            kind=kind,
            dedup_key=f"{kind}:{master.id}:{local.date()}",
            scheduled_at=now,
            payload={"master_id": master.id, "days": max(left, 0)},
            master_id=master.id,
        )
        planned += 1 if created else 0
    return planned


# ---------------------------------------------------------------- реактивация


async def plan_reactivation(session: AsyncSession, now: datetime) -> int:
    planned = 0
    for master in await _active_masters(session, now):
        tz = ZoneInfo(master.tz)
        local = now.astimezone(tz)
        if local.hour != REACTIVATION_HOUR:
            continue
        planned += await _reactivate_master(session, master, now, local.date())
    return planned


async def _reactivate_master(
    session: AsyncSession, master: Master, now: datetime, today: date
) -> int:
    rows = await session.execute(
        select(MasterClient, Client)
        .join(Client, Client.id == MasterClient.client_id)
        .where(
            MasterClient.master_id == master.id,
            MasterClient.marketing_opt_out.is_(False),
            MasterClient.last_visit_at.isnot(None),
            Client.tg_user_id.isnot(None),
            Client.is_bot_blocked.is_(False),
        )
    )

    services = {s.id: s for s in await repo.active_services(session, master.id)}
    if not services:
        return 0

    planned = 0
    for link, client in rows:
        days = (now - link.last_visit_at).days
        dormant = days >= DORMANT_DAYS

        cycle = link.avg_cycle_days or _default_cycle(services)
        if not dormant and days < cycle - CYCLE_SLACK_DAYS:
            continue

        if await repo.future_bookings_of_client(session, master.id, client.id, now):
            continue
        if not await outbox.marketing_allowed(session, client.id, now):
            continue
        if await _recently_reactivated(session, client.id, now):
            continue

        service = await _last_service(session, master.id, client.id) or next(
            iter(services.values())
        )
        created = await outbox.enqueue(
            session,
            chat_id=client.tg_user_id,
            kind="reactivation",
            dedup_key=f"react:{master.id}:{client.id}:{today}",
            scheduled_at=now,
            payload={
                "master_id": master.id,
                "client_id": client.id,
                "service_id": service.id,
                "days": days,
                "dormant": dormant,
            },
            master_id=master.id,
            client_id=client.id,
            is_marketing=True,
        )
        planned += 1 if created else 0
    return planned


def _default_cycle(services: dict[int, Service]) -> int:
    cycles = [s.cycle_days for s in services.values() if s.cycle_days]
    return min(cycles) if cycles else 28


async def _last_service(
    session: AsyncSession, master_id: int, client_id: int
) -> Service | None:
    booking = await session.scalar(
        select(Booking)
        .where(
            Booking.master_id == master_id,
            Booking.client_id == client_id,
            Booking.status == BookingStatus.completed,
        )
        .order_by(Booking.starts_at.desc())
        .limit(1)
    )
    if booking is None:
        return None
    service = await session.get(Service, booking.service_id)
    return service if service and service.is_active else None


async def _recently_reactivated(
    session: AsyncSession, client_id: int, now: datetime
) -> bool:
    from app.db.enums import OutboxStatus
    from app.db.models import Outbox

    recent = await session.scalar(
        select(Outbox.id)
        .where(
            Outbox.client_id == client_id,
            Outbox.kind == "reactivation",
            Outbox.status == OutboxStatus.sent,
            Outbox.sent_at >= now - timedelta(days=REACTIVATION_COOLDOWN_DAYS),
        )
        .limit(1)
    )
    return recent is not None


async def _active_masters(session: AsyncSession, now: datetime) -> list[Master]:
    """Только с действующей подпиской: автоматика — это и есть платная часть."""
    return await repo.masters_with_active_plan(session, now)


def next_run_after(now: datetime, tz: ZoneInfo, hour: int) -> datetime:
    """Ближайшее наступление указанного часа в поясе мастера."""
    local = now.astimezone(tz)
    target = datetime.combine(local.date(), time(hour), tzinfo=tz)
    if target <= local:
        target += timedelta(days=1)
    return target.astimezone(UTC)
