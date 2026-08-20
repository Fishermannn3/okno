"""Мастер подтверждает запись и сама назначает ей время.

Прайс знает, сколько идёт маникюр вообще. Но одной клиентке нужен час, а
другой три — и знает это только мастер, ровно в ту секунду, когда видит имя
в уведомлении. Поэтому выбор длительности стоит прямо в подтверждении, а не
спрятан в настройках, куда никто не зайдёт.

Уборка после клиента — второе число, которое мастер держала в голове.
Расписание закрывает работу вместе с ней, но клиентке видно только работу.
"""

import uuid
from datetime import timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.db import repo
from app.db.models import Booking, Client, Master, Service
from app.domain import fmt
from app.domain.errors import SlotTaken
from app.domain.slots import BUFFER_LADDER, DURATION_LADDER, fitting
from app.logging_setup import get_logger
from app.services import booking as booking_service
from app.texts import ru

log = get_logger(__name__)
router = Router(name="confirm")



async def duration_keyboard(session: AsyncSession, booking: Booking):
    """Кнопки под уведомлением о новой записи.

    Показываем только то, что действительно влезает до следующей занятой
    минуты: кнопка, после которой база откажет, хуже, чем её отсутствие.
    """
    room = await booking_service.room_for(session, booking)
    options = fitting(DURATION_LADDER, booking.duration_min, room - booking.buffer_min)
    return kb.master_duration(booking.id, options, booking.duration_min)


async def _own(
    call: CallbackQuery, session: AsyncSession
) -> tuple[Master, Booking, Service, Client] | None:
    """Запись, уведомление о которой пришло именно этому мастеру."""
    try:
        booking_id = uuid.UUID(hex=call.data.split(":")[1])
    except (ValueError, IndexError):
        return None

    master = await repo.master_by_tg(session, call.from_user.id)
    booking = await repo.booking_by_id(session, booking_id)
    if master is None or booking is None or booking.master_id != master.id:
        return None

    service = await session.get(Service, booking.service_id)
    client = await session.get(Client, booking.client_id)
    if service is None or client is None:
        return None
    return master, booking, service, client


def _minutes(call: CallbackQuery) -> int | None:
    try:
        return int(call.data.split(":")[2])
    except (ValueError, IndexError):
        return None


def _head(booking: Booking, service: Service, client: Client, master: Master) -> str:
    """Шапка карточки: до какого часа мастер занята этой клиенткой."""
    tz = ZoneInfo(master.tz)
    today = booking.starts_at.astimezone(tz).date()
    work_ends = booking.starts_at + timedelta(minutes=booking.duration_min)
    return ru.CONFIRMED_HEAD.format(
        client=client.name,
        service=service.title,
        when=fmt.when(booking.starts_at, tz, today),
        until=fmt.clock(work_ends, tz),
        duration=fmt.duration(booking.duration_min),
    )


# ---------------------------------------------------------------- шаг 1: работа


@router.callback_query(F.data.startswith("bcf:"))
async def set_work_time(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    found = await _own(call, session)
    minutes = _minutes(call)
    if found is None or minutes is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    master, booking, service, client = found
    was_pending = booking.confirmed_at is None

    try:
        await booking_service.set_duration(session, booking, duration_min=minutes)
    except SlotTaken:
        await call.answer(ru.ERR_NO_ROOM, show_alert=True)
        return

    await booking_service.confirm_booking(session, booking)

    room = await booking_service.room_for(session, booking) - booking.duration_min
    await call.message.edit_text(
        _head(booking, service, client, master) + ru.ASK_BUFFER,
        reply_markup=kb.master_buffer(
            booking.id, fitting(BUFFER_LADDER, booking.buffer_min, room), booking.buffer_min
        ),
    )
    await call.answer()

    # Клиентке важно знать, что мастер увидела запись, и сколько занять времени
    # в своём дне. Про уборку после неё ей знать незачем.
    if was_pending:
        await _tell_client(bot, master, booking, service, client)

    log.info("booking_confirmed_by_master", booking_id=str(booking.id), minutes=minutes)


# ---------------------------------------------------------------- шаг 2: уборка


@router.callback_query(F.data.startswith("bbf:"))
async def set_buffer(call: CallbackQuery, session: AsyncSession) -> None:
    found = await _own(call, session)
    minutes = _minutes(call)
    if found is None or minutes is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    master, booking, service, client = found
    try:
        await booking_service.set_duration(
            session, booking, duration_min=booking.duration_min, buffer_min=minutes
        )
    except SlotTaken:
        await call.answer(ru.ERR_NO_ROOM, show_alert=True)
        return

    tz = ZoneInfo(master.tz)
    today = booking.starts_at.astimezone(tz).date()
    work_ends = booking.starts_at + timedelta(minutes=booking.duration_min)
    tail = (
        ru.BOOKING_SET_BUFFER.format(buffer=fmt.duration(booking.buffer_min))
        if booking.buffer_min
        else ""
    )
    await call.message.edit_text(
        ru.BOOKING_SET.format(
            client=client.name,
            service=service.title,
            when=fmt.when(booking.starts_at, tz, today),
            until=fmt.clock(work_ends, tz),
            duration=fmt.duration(booking.duration_min),
            buffer=tail,
        )
    )
    await call.answer()
    log.info("booking_buffer_set", booking_id=str(booking.id), minutes=minutes)


async def _tell_client(
    bot: Bot, master: Master, booking: Booking, service: Service, client: Client
) -> None:
    tz = ZoneInfo(master.tz)
    today = booking.starts_at.astimezone(tz).date()
    try:
        await bot.send_message(
            client.tg_user_id,
            ru.CONFIRMED_FOR_CLIENT.format(
                service=service.title,
                when=fmt.when(booking.starts_at, tz, today),
                duration=fmt.duration(booking.duration_min),
            ),
        )
    except Exception as exc:  # noqa: BLE001 — мастер не должна страдать из-за клиента
        log.warning("client_notify_failed", client_id=client.id, error=str(exc))
