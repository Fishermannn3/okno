"""Мастер записывает клиента сама: из инстаграма, по звонку, с порога.

Без этого бот знает только часть дня, а значит врёт. Он предложит клиентке
время, которое на самом деле занято, и посчитает выручку меньше настоящей.
Мастер, вынужденная вести и бот, и блокнот, через две недели бросит бот —
и будет права.

Клиентки может не быть в Telegram вовсе. Такую заводим «призраком»: карточка,
история и деньги у неё есть, а напоминание вместо неё получает мастер. Врать
про отправленное сообщение хуже, чем честно попросить позвонить самой.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.handlers.confirm import duration_keyboard
from app.db import repo
from app.db.enums import Actor, BookingSource, BookingStatus
from app.db.models import Client, Master, Service
from app.domain import fmt
from app.domain.errors import SlotTaken
from app.logging_setup import get_logger
from app.services import booking as booking_service
from app.texts import ru

log = get_logger(__name__)
router = Router(name="master_add")

#: На сколько дней вперёд мастер может записать руками.
ADD_HORIZON_DAYS = 30


class AddBooking(StatesGroup):
    client = State()
    name = State()
    phone = State()
    service = State()
    day = State()
    time = State()


async def _master(event, session: AsyncSession) -> Master | None:
    return await repo.master_by_tg(session, event.from_user.id)


# ---------------------------------------------------------------- кого


@router.message(Command("add"))
async def cmd_add(message: Message, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(message, session)
    if master is None:
        return

    await state.clear()
    await state.set_state(AddBooking.client)
    rows = await repo.master_clients(session, master.id)
    await message.answer(ru.ADD_PICK_CLIENT, reply_markup=kb.add_clients(rows))


@router.callback_query(F.data == "abadd")
async def add_from_day(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    """Та же запись руками, но из списка дня — там она и вспоминается."""
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    await state.clear()
    await state.set_state(AddBooking.client)
    rows = await repo.master_clients(session, master.id)
    await call.message.answer(ru.ADD_PICK_CLIENT, reply_markup=kb.add_clients(rows))
    await call.answer()


@router.callback_query(AddBooking.client, F.data == "abnew")
async def new_client(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddBooking.name)
    await call.message.edit_text(ru.ADD_ASK_NAME)
    await call.answer()


@router.message(AddBooking.name, F.text)
async def got_name(message: Message, state: FSMContext) -> None:
    await state.update_data(new_name=message.text.strip()[:120])
    await state.set_state(AddBooking.phone)
    await message.answer(ru.ADD_ASK_PHONE)


@router.message(AddBooking.phone, Command("skip"))
async def skip_phone(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    await _create_ghost(message, session, state, phone=None)


@router.message(AddBooking.phone, F.text)
async def got_phone(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    await _create_ghost(message, session, state, phone=message.text.strip()[:20])


async def _create_ghost(
    message: Message, session: AsyncSession, state: FSMContext, *, phone: str | None
) -> None:
    master = await _master(message, session)
    if master is None:
        return

    data = await state.get_data()
    client = await repo.create_ghost_client(session, name=data["new_name"], phone=phone)
    await repo.upsert_link(session, master.id, client.id)
    await state.update_data(client_id=client.id)
    log.info("ghost_client_created", master_id=master.id, client_id=client.id)
    await _ask_service(message, session, master, state)


@router.callback_query(AddBooking.client, F.data.startswith("abc:"))
async def pick_client(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    await state.update_data(client_id=int(call.data.split(":")[1]))
    await _ask_service(call.message, session, master, state, edit=True)
    await call.answer()


# ---------------------------------------------------------------- что


async def _ask_service(
    message: Message,
    session: AsyncSession,
    master: Master,
    state: FSMContext,
    *,
    edit: bool = False,
) -> None:
    await state.set_state(AddBooking.service)
    services = await repo.active_services(session, master.id)
    send = message.edit_text if edit else message.answer
    await send(ru.ADD_PICK_SERVICE, reply_markup=kb.add_services(services))


@router.callback_query(AddBooking.service, F.data.startswith("abs:"))
async def pick_service(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    service_id = int(call.data.split(":")[1])
    await state.update_data(service_id=service_id)
    await state.set_state(AddBooking.day)

    service = await session.get(Service, service_id)
    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    days = await booking_service.available_slots(
        session,
        master,
        service,
        date_from=today,
        date_to=today + timedelta(days=ADD_HORIZON_DAYS),
    )
    available = [(d.day, len(d.slots)) for d in days if d.slots]
    if not available:
        await call.message.edit_text(ru.ADD_NO_DAYS)
        await state.clear()
        await call.answer()
        return

    await call.message.edit_text(
        ru.ADD_PICK_DAY, reply_markup=kb.add_days(available, today)
    )
    await call.answer()


# ---------------------------------------------------------------- когда


@router.callback_query(AddBooking.day, F.data.startswith("abd:"))
async def pick_day(call: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    day = fmt.from_epoch_day(int(call.data.split(":")[1]))
    data = await state.get_data()
    service = await session.get(Service, data["service_id"])
    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()

    days = await booking_service.available_slots(
        session, master, service, date_from=day, date_to=day
    )
    slots = days[0].slots if days else []
    if not slots:
        await call.answer(ru.ADD_NO_SLOTS, show_alert=True)
        return

    await state.set_state(AddBooking.time)
    await call.message.edit_text(
        ru.ADD_PICK_TIME.format(day=fmt.day_label(day, today)),
        reply_markup=kb.add_times(slots, tz),
    )
    await call.answer()


@router.callback_query(AddBooking.time, F.data.startswith("abt:"))
async def pick_time(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    data = await state.get_data()
    starts_at = fmt.from_epoch_minutes(int(call.data.split(":")[1]))
    service = await session.get(Service, data["service_id"])
    client = await session.get(Client, data["client_id"])
    if service is None or client is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        await state.clear()
        return

    try:
        booking = await booking_service.create_booking(
            session,
            master=master,
            client=client,
            service=service,
            starts_at=starts_at,
            source=BookingSource.master,
            created_by=Actor.master,
        )
    except SlotTaken:
        await call.answer(ru.ERR_SLOT_TAKEN, show_alert=True)
        return

    # Свою же запись мастер не подтверждает: она её и создала.
    booking.status = BookingStatus.confirmed
    booking.confirmed_at = datetime.now(UTC)
    await session.flush()
    await state.clear()

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    text = ru.ADD_DONE.format(
        client=fmt.mention(client.name, client.tg_user_id, client.username),
        service=service.title,
        when=fmt.when(booking.starts_at, tz, today),
        until=fmt.clock(booking.starts_at + timedelta(minutes=booking.duration_min), tz),
        duration=fmt.duration(booking.duration_min),
    )
    if client.tg_user_id is None:
        text += ru.ADD_DONE_OFFLINE.format(client=client.name)
    text += ru.ASK_WORK_TIME.format(planned=fmt.duration(booking.duration_min))

    await call.message.edit_text(
        text, reply_markup=await duration_keyboard(session, booking)
    )
    await call.answer()
    log.info(
        "booking_added_by_master",
        booking_id=str(booking.id),
        master_id=master.id,
        offline=client.tg_user_id is None,
    )
