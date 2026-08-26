"""Ответы на автоматические сообщения: подтверждение, отзыв, лист ожидания."""

import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.handlers import confirm as confirm_kb
from app.bot.security import has_access
from app.db import repo
from app.db.enums import BookingSource, WaitlistStatus
from app.db.models import Booking, Client, Master, Review, Service, WaitlistEntry
from app.domain import fmt
from app.domain.errors import SlotTaken, TooLate
from app.domain.slots import HORIZON_DAYS
from app.logging_setup import get_logger
from app.services import booking as booking_service
from app.services import waitlist as waitlist_service
from app.texts import ru

log = get_logger(__name__)
router = Router(name="automation")


class ReviewText(StatesGroup):
    value = State()


async def _own_booking(call: CallbackQuery, session: AsyncSession) -> Booking | None:
    try:
        booking_id = uuid.UUID(hex=call.data.split(":")[1])
    except (ValueError, IndexError):
        return None
    booking = await repo.booking_by_id(session, booking_id)
    client = await repo.client_by_tg(session, call.from_user.id)
    if booking is None or client is None or booking.client_id != client.id:
        return None
    return booking


# ---------------------------------------------------------------- подтверждение


@router.callback_query(F.data.startswith("cf:"))
async def confirm(call: CallbackQuery, session: AsyncSession) -> None:
    booking = await _own_booking(call, session)
    if booking is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    await booking_service.confirm_booking(session, booking)
    await call.message.edit_text(ru.CONFIRMED)
    await call.answer(ru.CONFIRMED_ALERT)
    log.info("booking_confirmed", booking_id=str(booking.id))


# ---------------------------------------------------------------- отзыв


@router.callback_query(F.data.startswith("rv:"))
async def save_rating(
    call: CallbackQuery, session: AsyncSession, state: FSMContext, bot: Bot
) -> None:
    booking = await _own_booking(call, session)
    if booking is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    rating = int(call.data.split(":")[2])
    review = await session.scalar(select(Review).where(Review.booking_id == booking.id))
    if review is None:
        review = Review(
            master_id=booking.master_id,
            client_id=booking.client_id,
            booking_id=booking.id,
            rating=rating,
        )
        session.add(review)
    else:
        review.rating = rating
    review.answered_at = datetime.now(UTC)
    await session.flush()

    stars = "⭐" * rating
    await call.message.edit_text(ru.REVIEW_THANKS.format(stars=stars))
    await call.message.answer(ru.REVIEW_ASK_TEXT)
    await state.set_state(ReviewText.value)
    await state.update_data(review_id=review.id)
    await call.answer()

    await _notify_master_review(bot, session, booking, stars, "")
    log.info("review_saved", booking_id=str(booking.id), rating=rating)


@router.message(ReviewText.value, F.text)
async def save_review_text(
    message: Message, session: AsyncSession, state: FSMContext, bot: Bot
) -> None:
    data = await state.get_data()
    review = await session.get(Review, data["review_id"])
    await state.clear()
    if review is None:
        return

    review.text = message.text.strip()[:2000]
    await session.flush()
    await message.answer(ru.REVIEW_TEXT_SAVED)

    booking = await repo.booking_by_id(session, review.booking_id)
    if booking is not None:
        await _notify_master_review(
            bot, session, booking, "⭐" * review.rating, review.text
        )


async def _notify_master_review(
    bot: Bot, session: AsyncSession, booking: Booking, stars: str, text: str
) -> None:
    master = await session.get(Master, booking.master_id)
    client = await session.get(Client, booking.client_id)
    if master is None:
        return
    try:
        await bot.send_message(
            master.tg_user_id,
            ru.REVIEW_FOR_MASTER.format(
                client=client.name if client else "—", stars=stars, text=text
            ),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("master_notify_failed", master_id=master.id, error=str(exc))


# ---------------------------------------------------------------- лист ожидания


@router.callback_query(F.data.startswith("wl:"))
async def join_waitlist(call: CallbackQuery, session: AsyncSession) -> None:
    service = await session.get(Service, int(call.data.split(":")[1]))
    if service is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    master = await session.get(Master, service.master_id)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    if not await has_access(session, call.from_user.id, master.id):
        await call.answer(ru.ERR_NO_ACCESS, show_alert=True)
        return

    client = await repo.upsert_client(
        session,
        tg_user_id=call.from_user.id,
        name=call.from_user.full_name,
        username=call.from_user.username,
    )
    await repo.upsert_link(session, master.id, client.id)

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    await waitlist_service.join(
        session,
        master=master,
        client_id=client.id,
        service=service,
        date_from=today,
        date_to=today + timedelta(days=HORIZON_DAYS),
    )

    await call.message.edit_text(ru.WAITLIST_JOINED.format(service=service.title))
    await call.answer()
    log.info("waitlist_joined", master_id=master.id, client_id=client.id)


@router.callback_query(F.data.startswith("wla:"))
async def accept_offer(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    client = await repo.client_by_tg(session, call.from_user.id)
    if client is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    entry = await waitlist_service.active_entry(
        session, int(call.data.split(":")[1]), client.id
    )
    if entry is None or entry.status is not WaitlistStatus.offered:
        await call.answer(ru.WAITLIST_EXPIRED, show_alert=True)
        return

    master = await session.get(Master, entry.master_id)
    service = await session.get(Service, entry.service_id)
    if master is None or service is None or entry.offered_slot_start is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    try:
        booking = await booking_service.create_booking(
            session,
            master=master,
            client=client,
            service=service,
            starts_at=entry.offered_slot_start,
            source=BookingSource.waitlist,
            idempotency_key=f"wl:{entry.id}:{fmt.epoch_minutes(entry.offered_slot_start)}",
        )
    except SlotTaken:
        # Кто-то оказался быстрее. Заявку не трогаем: человек ждёт дальше.
        entry.status = WaitlistStatus.active
        entry.offered_slot_start = None
        entry.offer_expires_at = None
        await session.flush()
        await call.message.edit_text(ru.WAITLIST_TAKEN)
        await call.answer()
        return
    except TooLate:
        await call.answer(ru.ERR_TOO_LATE, show_alert=True)
        return

    entry.status = WaitlistStatus.converted
    entry.converted_booking_id = booking.id
    await session.flush()

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    text = ru.BOOKED.format(
        service=service.title,
        when=fmt.when(booking.starts_at, tz, today),
        price=fmt.money(booking.total_due),
    )
    if master.address:
        text += ru.BOOKED_ADDRESS.format(address=master.address)

    await call.message.edit_text(text, reply_markup=kb.after_booking(master.id))
    await call.answer()

    try:
        await bot.send_message(
            master.tg_user_id,
            ru.NEW_BOOKING_FOR_MASTER.format(
                client=fmt.mention(client.name, client.tg_user_id, client.username),
                service=service.title,
                when=fmt.when(booking.starts_at, tz, today),
                price=fmt.money(booking.total_due),
            )
            + ru.ASK_WORK_TIME.format(planned=fmt.duration(booking.duration_min)),
            reply_markup=await confirm_kb.duration_keyboard(session, booking),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("master_notify_failed", master_id=master.id, error=str(exc))

    log.info(
        "waitlist_converted",
        entry_id=entry.id,
        booking_id=str(booking.id),
        master_id=master.id,
    )


@router.callback_query(F.data.startswith("wls:"))
async def skip_offer(call: CallbackQuery, session: AsyncSession) -> None:
    client = await repo.client_by_tg(session, call.from_user.id)
    if client is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    entry = await waitlist_service.active_entry(
        session, int(call.data.split(":")[1]), client.id
    )
    if entry is not None:
        entry.status = WaitlistStatus.active
        entry.offered_slot_start = None
        entry.offer_expires_at = None
        await session.flush()

    await call.message.edit_text(ru.WAITLIST_SKIPPED)
    await call.answer()


async def offer_freed_slot(
    session: AsyncSession,
    *,
    master: Master,
    booking: Booking,
    exclude_client_id: int | None = None,
) -> int:
    """Освободившийся слот уходит в лист ожидания, а не пропадает."""
    from app.services import outbox

    tz = ZoneInfo(master.tz)
    duration = int((booking.ends_at - booking.starts_at).total_seconds() // 60)

    candidates = await waitlist_service.candidates_for(
        session,
        master=master,
        starts_at=booking.starts_at,
        duration_min=duration,
        tz=tz,
        exclude_client_id=exclude_client_id,
    )
    if not candidates:
        return 0

    offers = await waitlist_service.make_offers(
        session, candidates, starts_at=booking.starts_at
    )
    now = datetime.now(UTC)
    ttl = int((offers[0].expires_at - now).total_seconds() // 60) if offers else 20

    queued = 0
    for offer in offers:
        client = await session.get(Client, offer.entry.client_id)
        if client is None or client.tg_user_id is None or client.is_bot_blocked:
            continue
        created = await outbox.enqueue(
            session,
            chat_id=client.tg_user_id,
            kind="waitlist_offer",
            dedup_key=f"wl:{offer.entry.id}:{fmt.epoch_minutes(offer.starts_at)}",
            scheduled_at=now,
            payload={"entry_id": offer.entry.id, "ttl": ttl},
            master_id=master.id,
            client_id=client.id,
        )
        queued += 1 if created else 0

    log.info(
        "waitlist_offered",
        master_id=master.id,
        candidates=len(candidates),
        offered=queued,
    )
    return queued


__all__ = ["offer_freed_slot", "router", "WaitlistEntry"]
