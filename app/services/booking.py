"""Создание, отмена и перенос записи.

Здесь единственное место, где запись появляется в базе. Всё, что нужно знать
о гонках: последний арбитр — ограничение bookings_no_overlap. Любая проверка
занятости до вставки — это забота об удобстве, а не о корректности.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repo
from app.db.enums import Actor, BookingSource, BookingStatus
from app.db.models import Booking, Client, Master, Service
from app.domain.errors import BookingLimit, ServiceInactive, SlotTaken, TooLate
from app.domain.slots import (
    HORIZON_DAYS,
    MIN_LEAD_MIN,
    SlotRequest,
    free_slots,
    group_by_day,
)

MAX_FUTURE_BOOKINGS = 3


@dataclass(frozen=True, slots=True)
class DaySlots:
    day: date
    slots: list[datetime]


def business_date_of(moment: datetime, tz: ZoneInfo) -> date:
    """Рабочий день в поясе мастера.

    Считать от UTC нельзя: вечерняя запись уедет в соседний день и испортит
    выручку — там, где для мастера это ещё сегодня.
    """
    return moment.astimezone(tz).date()


async def available_slots(
    session: AsyncSession,
    master: Master,
    service: Service,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    now: datetime | None = None,
) -> list[DaySlots]:
    """Свободные окна, разложенные по дням в поясе мастера."""
    now = now or datetime.now(UTC)
    tz = ZoneInfo(master.tz)
    today = now.astimezone(tz).date()

    date_from = date_from or today
    date_to = date_to or today + timedelta(days=HORIZON_DAYS)

    window_start = datetime.combine(date_from, datetime.min.time(), tzinfo=tz)
    window_end = datetime.combine(
        date_to + timedelta(days=1), datetime.min.time(), tzinfo=tz
    )

    request = SlotRequest(
        tz=tz,
        date_from=date_from,
        date_to=date_to,
        duration_min=service.duration_min,
        buffer_min=service.buffer_min,
        working_hours=await repo.working_hours_map(session, master.id),
        busy=await repo.busy_intervals(
            session, master.id, window_start.astimezone(UTC), window_end.astimezone(UTC)
        ),
        now=now,
    )
    grouped = group_by_day(free_slots(request), tz)
    return [DaySlots(day, slots) for day, slots in sorted(grouped.items())]


async def create_booking(
    session: AsyncSession,
    *,
    master: Master,
    client: Client,
    service: Service,
    starts_at: datetime,
    source: BookingSource = BookingSource.direct,
    created_by: Actor = Actor.client,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> Booking:
    now = now or datetime.now(UTC)

    if idempotency_key:
        existing = await repo.booking_by_idempotency(session, idempotency_key)
        if existing is not None:
            return existing

    if not service.is_active:
        raise ServiceInactive

    if starts_at < now + timedelta(minutes=MIN_LEAD_MIN):
        raise TooLate

    if created_by is Actor.client:
        taken = await repo.count_future_bookings(session, master.id, client.id, now)
        if taken >= MAX_FUTURE_BOOKINGS:
            raise BookingLimit

    tz = ZoneInfo(master.tz)
    booking = Booking(
        id=uuid.uuid4(),
        master_id=master.id,
        client_id=client.id,
        service_id=service.id,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=service.duration_min + service.buffer_min),
        duration_min=service.duration_min,
        buffer_min=service.buffer_min,
        business_date=business_date_of(starts_at, tz),
        status=BookingStatus.pending,
        source=source,
        price_amount=service.price,
        discount_amount=0,
        points_amount=0,
        idempotency_key=idempotency_key,
        created_by=created_by,
    )

    try:
        # Точка сохранения: при столкновении откатывается только вставка,
        # а сессия остаётся живой, чтобы сразу предложить другие окна.
        async with session.begin_nested():
            session.add(booking)
            await session.flush()
    except IntegrityError as exc:
        if _violated(exc) in {"bookings_no_overlap", "uq_bookings_idempotency_key"}:
            if idempotency_key:
                existing = await repo.booking_by_idempotency(session, idempotency_key)
                if existing is not None:
                    return existing
            raise SlotTaken from exc
        raise

    return booking


def _violated(exc: IntegrityError) -> str:
    """Имя нарушенного ограничения — psycopg отдаёт его в диагностике."""
    diag = getattr(exc.orig, "diag", None)
    name = getattr(diag, "constraint_name", None)
    if name:
        return name
    text = str(exc.orig)
    for candidate in ("bookings_no_overlap", "uq_bookings_idempotency_key"):
        if candidate in text:
            return candidate
    return ""


async def cancel_booking(
    session: AsyncSession,
    booking: Booking,
    *,
    by_client: bool,
    reason: str | None = None,
    now: datetime | None = None,
) -> Booking:
    booking.status = (
        BookingStatus.cancelled_by_client if by_client else BookingStatus.cancelled_by_master
    )
    booking.cancelled_at = now or datetime.now(UTC)
    booking.cancel_reason = reason
    await session.flush()
    return booking


async def confirm_booking(
    session: AsyncSession, booking: Booking, *, now: datetime | None = None
) -> Booking:
    if booking.status is BookingStatus.pending:
        booking.status = BookingStatus.confirmed
    booking.confirmed_at = now or datetime.now(UTC)
    await session.flush()
    return booking


async def reschedule_booking(
    session: AsyncSession,
    booking: Booking,
    *,
    master: Master,
    service: Service,
    new_starts_at: datetime,
    now: datetime | None = None,
) -> Booking:
    """Перенос — одна транзакция: старое время освобождается только вместе
    с успешным захватом нового.

    Порядок важен. Сначала снимаем старую запись — иначе она помешает сама
    себе при сдвиге на полчаса, когда новое время пересекается со старым.
    Если вставка не удалась, откат точки сохранения возвращает всё как было.
    """
    now = now or datetime.now(UTC)

    if new_starts_at < now + timedelta(minutes=MIN_LEAD_MIN):
        raise TooLate

    tz = ZoneInfo(master.tz)
    moved = Booking(
        id=uuid.uuid4(),
        master_id=master.id,
        client_id=booking.client_id,
        service_id=service.id,
        starts_at=new_starts_at,
        ends_at=new_starts_at + timedelta(minutes=booking.duration_min + booking.buffer_min),
        duration_min=booking.duration_min,
        buffer_min=booking.buffer_min,
        business_date=business_date_of(new_starts_at, tz),
        status=BookingStatus.pending,
        source=booking.source,
        price_amount=booking.price_amount,
        discount_amount=booking.discount_amount,
        points_amount=booking.points_amount,
        created_by=booking.created_by,
    )

    try:
        async with session.begin_nested():
            booking.status = BookingStatus.cancelled_by_client
            booking.cancelled_at = now
            booking.cancel_reason = "перенос"
            await session.flush()

            session.add(moved)
            await session.flush()
    except IntegrityError as exc:
        # Откат вернул строку в базе, но объект в памяти протух. Без перечитки
        # первое же обращение к его полям уйдёт в ленивую загрузку и упадёт.
        await session.refresh(booking)
        if _violated(exc) == "bookings_no_overlap":
            raise SlotTaken from exc
        raise

    return moved

#: Дольше рабочего дня подтверждать нечего — это уже не запись, а опечатка.
MAX_ROOM_MIN = 8 * 60


async def room_for(session: AsyncSession, booking: Booking) -> int:
    """Сколько минут можно занять от начала записи, никому не помешав."""
    following = await repo.next_busy_start(
        session, booking.master_id, booking.starts_at, exclude=booking.id
    )
    if following is None:
        return MAX_ROOM_MIN
    free = int((following - booking.starts_at).total_seconds() // 60)
    return max(0, min(MAX_ROOM_MIN, free))


async def set_duration(
    session: AsyncSession,
    booking: Booking,
    *,
    duration_min: int,
    buffer_min: int | None = None,
) -> Booking:
    """Меняет длительность записи, сдвигая только её конец.

    Начало неприкосновенно: клиентке уже названо время. Растянуть можно
    ровно до следующей занятой минуты — дальше база откажет ограничением,
    и это правильный ответ, а не сбой.
    """
    if buffer_min is None:
        buffer_min = booking.buffer_min

    try:
        async with session.begin_nested():
            booking.duration_min = duration_min
            booking.buffer_min = buffer_min
            booking.ends_at = booking.starts_at + timedelta(
                minutes=duration_min + buffer_min
            )
            await session.flush()
    except IntegrityError as exc:
        # Откат обнулил объект в памяти — без перечитки первое обращение
        # к полям уйдёт в ленивую загрузку и упадёт.
        await session.refresh(booking)
        if _violated(exc) == "bookings_no_overlap":
            raise SlotTaken from exc
        raise

    return booking



async def cancel_by_master(
    session: AsyncSession,
    booking: Booking,
    *,
    close_time: bool,
    reason: str | None = None,
    now: datetime | None = None,
) -> Booking:
    """Отмена мастером. Причина решает, что станет с освободившимся временем.

    Клиентка предупредила лично — время честно возвращается в продажу.
    Мастер не может работать — время закрывается вместе с записью: она не
    освободилась, а занята своим, и пускать туда другую нельзя. Без этого
    отмена «я заболела» через минуту приводит к новой записи на то же время.
    """
    starts_at, ends_at = booking.starts_at, booking.ends_at
    await cancel_booking(session, booking, by_client=False, reason=reason, now=now)

    if close_time:
        await repo.add_time_off(
            session, booking.master_id, starts_at, ends_at, reason or "мастер не смогла"
        )
    return booking
