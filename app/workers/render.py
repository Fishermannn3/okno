"""Сборка сообщения из задачи очереди.

Рендер возвращает None, когда сообщение потеряло смысл: запись отменили,
клиент уже пришёл, окно заняли. Отправить такое хуже, чем не отправить.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.db import repo
from app.db.enums import BLOCKING_STATUSES, BookingStatus, WaitlistStatus
from app.db.models import Client, Master, Outbox, Service, WaitlistEntry
from app.domain import fmt
from app.texts import ru

Rendered = tuple[str, InlineKeyboardMarkup | None]


async def render(session: AsyncSession, entry: Outbox) -> Rendered | None:
    handler = _HANDLERS.get(entry.kind)
    if handler is None:
        return None
    return await handler(session, entry)


async def _booking_context(session: AsyncSession, entry: Outbox):
    raw = entry.payload.get("booking_id")
    if not raw:
        return None
    booking = await repo.booking_by_id(session, uuid.UUID(raw))
    if booking is None:
        return None
    master = await session.get(Master, booking.master_id)
    service = await session.get(Service, booking.service_id)
    if master is None or service is None:
        return None
    return booking, master, service


async def _reminder_24h(session: AsyncSession, entry: Outbox) -> Rendered | None:
    ctx = await _booking_context(session, entry)
    if ctx is None:
        return None
    booking, master, service = ctx
    if booking.status not in BLOCKING_STATUSES:
        return None

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    client = await session.get(Client, booking.client_id)

    text = ru.REMIND_24H.format(
        name=_first_name(client),
        service=service.title,
        when=fmt.when(booking.starts_at, tz, today),
    )
    return text, kb.reminder(booking.id)


async def _reminder_2h(session: AsyncSession, entry: Outbox) -> Rendered | None:
    ctx = await _booking_context(session, entry)
    if ctx is None:
        return None
    booking, master, service = ctx
    if booking.status not in BLOCKING_STATUSES:
        return None

    tz = ZoneInfo(master.tz)
    text = ru.REMIND_2H.format(time=fmt.clock(booking.starts_at, tz))
    if master.address:
        text += ru.REMIND_ADDRESS.format(address=master.address)
    return text, None


async def _review_ask(session: AsyncSession, entry: Outbox) -> Rendered | None:
    ctx = await _booking_context(session, entry)
    if ctx is None:
        return None
    booking, master, service = ctx
    if booking.status is not BookingStatus.completed:
        return None

    text = ru.REVIEW_ASK.format(master=master.name, service=service.title)
    return text, kb.review(booking.id)


async def _master_morning(session: AsyncSession, entry: Outbox) -> Rendered | None:
    master = await session.get(Master, entry.payload["master_id"])
    if master is None:
        return None

    tz = ZoneInfo(master.tz)
    day = fmt.from_epoch_day(entry.payload["day"])
    bookings = await repo.bookings_of_day(session, master.id, day)
    if not bookings:
        return ru.MORNING_EMPTY, None

    total = Decimal(0)
    rows = ""
    risky = []
    for booking in bookings:
        service = await session.get(Service, booking.service_id)
        client = await session.get(Client, booking.client_id)
        mark = "✓" if booking.confirmed_at else "·"
        rows += ru.MORNING_ROW.format(
            time=fmt.clock(booking.starts_at, tz),
            client=client.name if client else "—",
            service=service.title if service else "—",
            price=fmt.money(booking.total_due),
            mark=mark,
        )
        total += Decimal(booking.total_due)
        if booking.confirmed_at is None:
            risky.append((booking, client))

    text = ru.MORNING_HEAD.format(
        count=f"{len(bookings)} {fmt.plural(len(bookings), 'запись', 'записи', 'записей')}",
        total=fmt.money(total),
    ) + rows

    for booking, client in risky:
        text += ru.MORNING_RISK.format(
            name=client.name if client else "—",
            time=fmt.clock(booking.starts_at, tz),
        )
    return text, None


async def _reactivation(session: AsyncSession, entry: Outbox) -> Rendered | None:
    master = await session.get(Master, entry.payload["master_id"])
    client = await session.get(Client, entry.payload["client_id"])
    service = await session.get(Service, entry.payload["service_id"])
    if master is None or client is None or service is None:
        return None

    # За время ожидания клиент мог записаться сам — тогда молчим.
    now = datetime.now(UTC)
    future = await repo.future_bookings_of_client(session, master.id, client.id, now)
    if future:
        return None

    template = ru.REACTIVATION_DORMANT if entry.payload.get("dormant") else ru.REACTIVATION
    text = template.format(
        name=_first_name(client),
        service=service.title.lower(),
        days=entry.payload.get("days", 0),
    )
    return text, kb.reactivation(service.id, master.id)


async def _waitlist_offer(session: AsyncSession, entry: Outbox) -> Rendered | None:
    wait = await session.get(WaitlistEntry, entry.payload["entry_id"])
    if wait is None or wait.status is not WaitlistStatus.offered:
        return None

    master = await session.get(Master, wait.master_id)
    service = await session.get(Service, wait.service_id)
    client = await session.get(Client, wait.client_id)
    if master is None or service is None or wait.offered_slot_start is None:
        return None

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    text = ru.WAITLIST_OFFER.format(
        name=_first_name(client),
        service=service.title,
        when=fmt.when(wait.offered_slot_start, tz, today),
        minutes=entry.payload.get("ttl", 20),
    )
    return text, kb.waitlist_offer(wait.id)


def _first_name(client: Client | None) -> str:
    if client is None:
        return ""
    return client.name.split()[0] if client.name else ""


async def _subscription_notice(session: AsyncSession, entry: Outbox) -> Rendered | None:
    master = await session.get(Master, entry.payload["master_id"])
    if master is None:
        return None

    days = entry.payload.get("days", 0)
    name = master.name.split()[0] if master.name else ""
    if entry.kind == "sub_warn":
        text = ru.SUB_WARN.format(
            name=name,
            days=days,
            word=fmt.plural(days, "день", "дня", "дней"),
        )
    else:
        text = ru.SUB_ENDED.format(name=name)
    return text, None


async def _reminder_offline(session: AsyncSession, entry: Outbox) -> Rendered | None:
    """Напоминание не клиентке, а мастеру: связаться с ней бот не может."""
    ctx = await _booking_context(session, entry)
    if ctx is None:
        return None
    booking, master, service = ctx
    if booking.status not in BLOCKING_STATUSES:
        return None

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    client = await session.get(Client, booking.client_id)
    return (
        ru.REMIND_OFFLINE.format(
            client=client.name if client else "—",
            service=service.title,
            when=fmt.when(booking.starts_at, tz, today),
            phone=(client.phone if client and client.phone else ru.PROFILE_EMPTY),
        ),
        None,
    )


_HANDLERS = {
    "reminder_24h": _reminder_24h,
    "reminder_2h": _reminder_2h,
    "reminder_offline": _reminder_offline,
    "review_ask": _review_ask,
    "master_morning": _master_morning,
    "reactivation": _reactivation,
    "waitlist_offer": _waitlist_offer,
    "sub_warn": _subscription_notice,
    "sub_ended": _subscription_notice,
}
