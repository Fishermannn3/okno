"""Сценарий клиента: услуга → день → время → подтверждение → запись.

Состояния диалога здесь не нужны: всё, что требуется кнопке, лежит в её
callback_data. Клиентка может вернуться к вчерашнему сообщению и нажать —
сработает или честно скажет, что окно занято.
"""

import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.handlers.automation import offer_freed_slot
from app.bot.handlers.confirm import duration_keyboard
from app.bot.security import has_access
from app.db import repo
from app.db.enums import BookingSource
from app.db.models import Booking, Master, Service
from app.domain import fmt
from app.domain.errors import (
    BookingLimit,
    DomainError,
    ServiceInactive,
    SlotTaken,
    TooLate,
)
from app.logging_setup import get_logger
from app.services import booking as booking_service
from app.texts import ru
from app.workers import planner

log = get_logger(__name__)
router = Router(name="client")

ALTERNATIVES_SHOWN = 3
ALBUM_LIMIT = 10
CANCEL_WINDOW_MIN = 120


async def _master_and_service(
    session: AsyncSession, service_id: int, tg_user_id: int
) -> tuple[Master, Service] | None:
    """Идентификаторы услуг последовательные, поэтому доступ проверяем всегда:
    иначе перебором можно вытащить чужой прайс и адрес."""
    service = await session.get(Service, service_id)
    if service is None:
        return None
    master = await session.get(Master, service.master_id)
    if master is None or not master.is_active:
        return None
    if not await has_access(session, tg_user_id, master.id):
        return None
    return master, service


def _service_caption(service: Service) -> dict[str, str]:
    return {
        "service": service.title,
        "duration": fmt.duration(service.duration_min),
        "price": fmt.money(service.price),
    }


# ---------------------------------------------------------------- меню


@router.callback_query(F.data.startswith("menu:"))
async def show_menu(call: CallbackQuery, session: AsyncSession) -> None:
    master_id = int(call.data.split(":")[1])
    master = await session.get(Master, master_id)
    if master is None:
        await call.answer(ru.MASTER_NOT_FOUND, show_alert=True)
        return
    if not await has_access(session, call.from_user.id, master_id):
        await call.answer(ru.ERR_NO_ACCESS, show_alert=True)
        return
    await call.message.edit_text(
        master_card(master),
        reply_markup=await master_menu_for(session, master),
    )
    await call.answer()


async def master_menu_for(session: AsyncSession, master: Master):
    """Вкладки показываем, только если мастеру есть что в них показать."""
    counts = await repo.photo_counts(session, master.id)
    reviews, _, _ = await repo.reviews_summary(session, master.id, limit=0)
    return kb.master_menu(
        master.id,
        has_address=bool(master.address),
        has_works=counts.get("work", 0) > 0,
        has_reviews=reviews > 0,
    )


def master_card(master: Master) -> str:
    text = ru.MASTER_CARD.format(name=master.name, niche=master.niche or "")
    if master.address:
        text += ru.MASTER_ADDRESS.format(address=master.address)
    return text.strip()


@router.callback_query(F.data.startswith("addr:"))
async def show_address(call: CallbackQuery, session: AsyncSession) -> None:
    master_id = int(call.data.split(":")[1])
    master = await session.get(Master, master_id)
    if master is None or not master.address:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    # Адрес мастера, работающего на дому, — это адрес её квартиры.
    if not await has_access(session, call.from_user.id, master_id):
        await call.answer(ru.ERR_NO_ACCESS, show_alert=True)
        return
    text = master.address + (f"\n{master.directions}" if master.directions else "")
    await call.answer(text, show_alert=True)


# ---------------------------------------------------------------- услуги


@router.callback_query(F.data.startswith("svcs:"))
async def choose_service(call: CallbackQuery, session: AsyncSession) -> None:
    master_id = int(call.data.split(":")[1])
    if not await has_access(session, call.from_user.id, master_id):
        await call.answer(ru.ERR_NO_ACCESS, show_alert=True)
        return
    services = await repo.active_services(session, master_id)
    if not services:
        await call.answer(ru.NO_SERVICES, show_alert=True)
        return
    await call.message.edit_text(
        ru.CHOOSE_SERVICE, reply_markup=kb.services(services, master_id)
    )
    await call.answer()


# ---------------------------------------------------------------- дни


@router.callback_query(F.data.startswith("day:"))
async def choose_day(call: CallbackQuery, session: AsyncSession) -> None:
    found = await _master_and_service(session, int(call.data.split(":")[1]), call.from_user.id)
    if found is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    master, service = found

    tz = ZoneInfo(master.tz)
    today = datetime.now(tz).date()
    days = await booking_service.available_slots(session, master, service)

    if not days:
        await call.message.edit_text(
            ru.WAITLIST_ASK.format(service=service.title),
            reply_markup=kb.waitlist_join(service.id, master.id),
        )
        await call.answer()
        return

    await call.message.edit_text(
        ru.CHOOSE_DAY.format(**_service_caption(service)),
        reply_markup=kb.days(
            service.id, master.id, [(d.day, len(d.slots)) for d in days], today
        ),
    )
    await call.answer()


# ---------------------------------------------------------------- время


@router.callback_query(F.data.startswith("time:"))
async def choose_time(call: CallbackQuery, session: AsyncSession) -> None:
    _, service_id, epoch_day = call.data.split(":")
    found = await _master_and_service(session, int(service_id), call.from_user.id)
    if found is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    master, service = found

    day = fmt.from_epoch_day(int(epoch_day))
    tz = ZoneInfo(master.tz)
    days = await booking_service.available_slots(
        session, master, service, date_from=day, date_to=day
    )
    slots = days[0].slots if days else []

    if not slots:
        await call.answer(ru.NO_TIMES, show_alert=True)
        await choose_day(call, session)
        return

    await call.message.edit_text(
        ru.CHOOSE_TIME.format(service=service.title, day=fmt.day_full(day)),
        reply_markup=kb.times(service.id, slots, tz),
    )
    await call.answer()


# ---------------------------------------------------------------- подтверждение


@router.callback_query(F.data.startswith("pick:"))
async def confirm_slot(call: CallbackQuery, session: AsyncSession) -> None:
    _, service_id, epoch_min = call.data.split(":")
    found = await _master_and_service(session, int(service_id), call.from_user.id)
    if found is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    master, service = found

    slot = fmt.from_epoch_minutes(int(epoch_min))
    tz = ZoneInfo(master.tz)
    today = datetime.now(tz).date()

    text = ru.CONFIRM.format(
        **_service_caption(service), when=fmt.when(slot, tz, today)
    )
    if service.description:
        text += ru.CONFIRM_DESCRIPTION.format(text=service.description)
    if master.address:
        text += ru.CONFIRM_ADDRESS.format(address=master.address)

    await call.message.edit_text(text, reply_markup=kb.confirm(service.id, slot.astimezone(tz)))
    await call.answer()


# ---------------------------------------------------------------- запись


@router.callback_query(F.data.startswith("book:"))
async def make_booking(
    call: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    _, service_id, epoch_min = call.data.split(":")
    found = await _master_and_service(session, int(service_id), call.from_user.id)
    if found is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    master, service = found

    slot = fmt.from_epoch_minutes(int(epoch_min))
    tz = ZoneInfo(master.tz)
    today = datetime.now(tz).date()

    client = await repo.upsert_client(
        session,
        tg_user_id=call.from_user.id,
        name=call.from_user.full_name,
        username=call.from_user.username,
    )
    await repo.upsert_link(session, master.id, client.id)

    try:
        booking = await booking_service.create_booking(
            session,
            master=master,
            client=client,
            service=service,
            starts_at=slot,
            source=BookingSource.direct,
            # Повторный тап по той же кнопке не создаёт вторую запись.
            idempotency_key=f"tg:{call.from_user.id}:{service.id}:{epoch_min}",
        )
    except SlotTaken:
        await _offer_alternatives(call, session, master, service, tz)
        return
    except (TooLate, ServiceInactive, BookingLimit) as exc:
        await call.answer(_error_text(exc), show_alert=True)
        return

    text = ru.BOOKED.format(
        **_service_caption(service), when=fmt.when(booking.starts_at, tz, today)
    )
    if master.address:
        text += ru.BOOKED_ADDRESS.format(address=master.address)
    text += ru.BOOKED_HINT

    await call.message.edit_text(text, reply_markup=kb.after_booking(master.id))
    await call.answer()

    await planner.plan_reminders(session, datetime.now(UTC))
    await _notify_master(
        session, bot, master, booking, service,
        fmt.mention(client.name, client.tg_user_id, client.username), tz, today,
    )
    log.info(
        "booking_created",
        booking_id=str(booking.id),
        master_id=master.id,
        client_id=client.id,
        source=booking.source,
    )


def _error_text(exc: DomainError) -> str:
    return {
        "TOO_LATE": ru.ERR_TOO_LATE,
        "SERVICE_INACTIVE": ru.ERR_SERVICE_INACTIVE,
        "BOOKING_LIMIT": ru.ERR_BOOKING_LIMIT,
        "OUT_OF_HOURS": ru.ERR_OUT_OF_HOURS,
    }.get(exc.code, ru.ERR_GENERIC)


async def _offer_alternatives(
    call: CallbackQuery,
    session: AsyncSession,
    master: Master,
    service: Service,
    tz: ZoneInfo,
) -> None:
    """Проиграл гонку — не оставляем клиента с сообщением об ошибке."""
    days = await booking_service.available_slots(session, master, service)
    nearest = [slot for day in days for slot in day.slots][:ALTERNATIVES_SHOWN]
    if not nearest:
        await call.message.edit_text(
            ru.WAITLIST_ASK.format(service=service.title),
            reply_markup=kb.waitlist_join(service.id, master.id),
        )
    else:
        await call.message.edit_text(
            ru.ERR_SLOT_TAKEN,
            reply_markup=kb.alternatives(service.id, nearest, tz, master.id),
        )
    await call.answer()


async def _notify_master(
    session: AsyncSession,
    bot: Bot,
    master: Master,
    booking: Booking,
    service: Service,
    client_name: str,
    tz: ZoneInfo,
    today: date,
) -> None:
    """Уведомление сразу с выбором времени: мастер видит имя и знает, сколько
    у этой клиентки уйдёт на самом деле. Один тап — и расписание честное."""
    try:
        await bot.send_message(
            master.tg_user_id,
            ru.NEW_BOOKING_FOR_MASTER.format(
                client=client_name,
                service=service.title,
                when=fmt.when(booking.starts_at, tz, today),
                price=fmt.money(booking.total_due),
            )
            + ru.ASK_WORK_TIME.format(planned=fmt.duration(booking.duration_min)),
            reply_markup=await duration_keyboard(session, booking),
        )
    except Exception as exc:  # noqa: BLE001 — клиент не должен страдать из-за мастера
        log.warning("master_notify_failed", master_id=master.id, error=str(exc))


# ---------------------------------------------------------------- мои записи


@router.callback_query(F.data.startswith("my:"))
async def my_bookings(call: CallbackQuery, session: AsyncSession) -> None:
    master_id = int(call.data.split(":")[1])
    if not await has_access(session, call.from_user.id, master_id):
        await call.answer(ru.ERR_NO_ACCESS, show_alert=True)
        return

    master = await session.get(Master, master_id)
    client = await repo.client_by_tg(session, call.from_user.id)
    if master is None or client is None:
        await call.answer(ru.MY_BOOKINGS_EMPTY, show_alert=True)
        return

    tz = ZoneInfo(master.tz)
    now = datetime.now(UTC)
    today = now.astimezone(tz).date()

    future = await repo.future_bookings_of_client(session, master.id, client.id, now)
    past = await repo.past_bookings_of_client(session, master.id, client.id)

    if not future and not past:
        await call.message.edit_text(
            ru.MY_BOOKINGS_EMPTY, reply_markup=kb.my_bookings([], master.id, tz)
        )
        await call.answer()
        return

    text = ru.MY_BOOKINGS_HEAD
    for item in future:
        service = await session.get(Service, item.service_id)
        text += ru.MY_BOOKING_ROW.format(
            when=fmt.when(item.starts_at, tz, today),
            service=service.title if service else "—",
            price=fmt.money(item.total_due),
        )
    if past:
        text += ru.MY_BOOKINGS_PAST
        for item in past:
            service = await session.get(Service, item.service_id)
            text += ru.MY_BOOKING_PAST_ROW.format(
                day=fmt.day_full(item.business_date),
                service=service.title if service else "—",
            )

    await call.message.edit_text(text, reply_markup=kb.my_bookings(future, master.id, tz))
    await call.answer()


# ---------------------------------------------------------------- перенос


@router.callback_query(F.data.startswith("rs:"))
async def reschedule_pick_day(call: CallbackQuery, session: AsyncSession) -> None:
    booking = await _own_booking(call, session)
    if booking is None:
        return
    master = await session.get(Master, booking.master_id)
    service = await session.get(Service, booking.service_id)
    tz = ZoneInfo(master.tz)
    today = datetime.now(tz).date()

    days = await booking_service.available_slots(session, master, service)
    if not days:
        await call.answer(ru.RESCHEDULE_NO_SLOTS, show_alert=True)
        return

    await call.message.edit_text(
        ru.RESCHEDULE_PICK_DAY.format(
            service=service.title, when=fmt.when(booking.starts_at, tz, today)
        ),
        reply_markup=kb.reschedule_days(
            booking.id, master.id, [(d.day, len(d.slots)) for d in days], today
        ),
    )
    await call.answer()


@router.callback_query(F.data.startswith("rsd:"))
async def reschedule_pick_time(call: CallbackQuery, session: AsyncSession) -> None:
    booking = await _own_booking(call, session)
    if booking is None:
        return
    master = await session.get(Master, booking.master_id)
    service = await session.get(Service, booking.service_id)
    tz = ZoneInfo(master.tz)

    day = fmt.from_epoch_day(int(call.data.split(":")[2]))
    days = await booking_service.available_slots(
        session, master, service, date_from=day, date_to=day
    )
    slots = days[0].slots if days else []
    if not slots:
        await call.answer(ru.NO_TIMES, show_alert=True)
        return

    await call.message.edit_text(
        ru.RESCHEDULE_PICK_TIME.format(service=service.title, day=fmt.day_full(day)),
        reply_markup=kb.reschedule_times(booking.id, slots, tz),
    )
    await call.answer()


@router.callback_query(F.data.startswith("rst:"))
async def do_reschedule(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    booking = await _own_booking(call, session)
    if booking is None:
        return
    master = await session.get(Master, booking.master_id)
    service = await session.get(Service, booking.service_id)
    tz = ZoneInfo(master.tz)
    today = datetime.now(tz).date()

    new_start = fmt.from_epoch_minutes(int(call.data.split(":")[2]))
    was = fmt.when(booking.starts_at, tz, today)

    try:
        moved = await booking_service.reschedule_booking(
            session,
            booking,
            master=master,
            service=service,
            new_starts_at=new_start,
        )
    except SlotTaken:
        await call.answer(ru.ERR_SLOT_TAKEN, show_alert=True)
        await reschedule_pick_day(call, session)
        return
    except TooLate:
        await call.answer(ru.ERR_TOO_LATE, show_alert=True)
        return

    await planner.cancel_reminders(session, booking.id)
    await offer_freed_slot(
        session, master=master, booking=booking, exclude_client_id=booking.client_id
    )

    now_text = fmt.when(moved.starts_at, tz, today)
    await call.message.edit_text(
        ru.RESCHEDULED.format(service=service.title, was=was, now=now_text),
        reply_markup=kb.after_booking(master.id),
    )
    await call.answer()

    try:
        await bot.send_message(
            master.tg_user_id,
            ru.RESCHEDULED_FOR_MASTER.format(
                client=call.from_user.full_name,
                service=service.title,
                was=was,
                now=now_text,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("master_notify_failed", master_id=master.id, error=str(exc))

    log.info("booking_rescheduled", old=str(booking.id), new=str(moved.id))


# ---------------------------------------------------------------- отмена


@router.callback_query(F.data.startswith("cx:"))
async def ask_cancel(call: CallbackQuery, session: AsyncSession) -> None:
    booking = await _own_booking(call, session)
    if booking is None:
        return
    master = await session.get(Master, booking.master_id)
    service = await session.get(Service, booking.service_id)
    tz = ZoneInfo(master.tz)
    today = datetime.now(tz).date()

    await call.message.edit_text(
        ru.CANCEL_ASK.format(
            service=service.title if service else "—",
            when=fmt.when(booking.starts_at, tz, today),
        ),
        reply_markup=kb.cancel_confirm(booking.id, master.id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("cxy:"))
async def do_cancel(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    booking = await _own_booking(call, session)
    if booking is None:
        return

    master = await session.get(Master, booking.master_id)
    service = await session.get(Service, booking.service_id)
    tz = ZoneInfo(master.tz)
    now = datetime.now(UTC)
    today = now.astimezone(tz).date()
    when_text = fmt.when(booking.starts_at, tz, today)

    await booking_service.cancel_booking(session, booking, by_client=True, now=now)
    await planner.cancel_reminders(session, booking.id)
    await offer_freed_slot(
        session, master=master, booking=booking, exclude_client_id=booking.client_id
    )

    await call.message.edit_text(
        ru.CANCELLED.format(when=when_text), reply_markup=kb.pick_another(master.id)
    )
    await call.answer()

    try:
        await bot.send_message(
            master.tg_user_id,
            ru.CANCELLED_FOR_MASTER.format(
                client=call.from_user.full_name,
                service=service.title if service else "—",
                when=when_text,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("master_notify_failed", master_id=master.id, error=str(exc))

    log.info("booking_cancelled", booking_id=str(booking.id), by="client")


async def _own_booking(call: CallbackQuery, session: AsyncSession) -> Booking | None:
    """Чужую запись отменить нельзя, даже подобрав идентификатор."""
    try:
        booking_id = uuid.UUID(hex=call.data.split(":")[1])
    except (ValueError, IndexError):
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return None

    booking = await repo.booking_by_id(session, booking_id)
    client = await repo.client_by_tg(session, call.from_user.id)
    if booking is None or client is None or booking.client_id != client.id:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return None
    return booking


# ---------------------------------------------------------------- витрина


@router.callback_query(F.data.startswith("works:"))
async def show_works(call: CallbackQuery, session: AsyncSession) -> None:
    master_id = int(call.data.split(":")[1])
    if not await has_access(session, call.from_user.id, master_id):
        await call.answer(ru.ERR_NO_ACCESS, show_alert=True)
        return

    master = await session.get(Master, master_id)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    works = await repo.photos_of(session, master_id, "work")
    if not works:
        await call.answer(ru.CLIENT_WORKS_EMPTY, show_alert=True)
        return

    await call.message.answer(ru.CLIENT_WORKS.format(name=master.name))
    await _send_album(call, [p.tg_file_id for p in works])

    if master.about:
        await call.message.answer(
            ru.CLIENT_ABOUT.format(name=master.name, about=master.about)
        )
    await call.answer()


async def _send_album(call: CallbackQuery, file_ids: list[str]) -> None:
    """Альбомом можно отправить не больше десяти фото за раз."""
    from aiogram.types import InputMediaPhoto

    for chunk_start in range(0, len(file_ids), ALBUM_LIMIT):
        chunk = file_ids[chunk_start : chunk_start + ALBUM_LIMIT]
        if len(chunk) == 1:
            await call.message.answer_photo(chunk[0])
        else:
            await call.message.answer_media_group(
                [InputMediaPhoto(media=file_id) for file_id in chunk]
            )


@router.callback_query(F.data.startswith("revs:"))
async def show_reviews(call: CallbackQuery, session: AsyncSession) -> None:
    master_id = int(call.data.split(":")[1])
    if not await has_access(session, call.from_user.id, master_id):
        await call.answer(ru.ERR_NO_ACCESS, show_alert=True)
        return

    count, average, latest = await repo.reviews_summary(session, master_id)
    if not count:
        await call.answer(ru.REVIEWS_EMPTY, show_alert=True)
        return

    text = ru.REVIEWS_HEAD.format(
        stars="⭐" * round(average),
        average=f"{average:.1f}",
        count=f"{count} {fmt.plural(count, 'оценка', 'оценки', 'оценок')}",
    )
    for review in latest:
        text += ru.REVIEWS_ROW.format(stars="⭐" * review.rating, text=review.text)

    await call.message.answer(text)
    await call.answer()
