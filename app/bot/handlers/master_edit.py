"""Настройки мастера: прайс, часы, выходные, клиенты.

Ввод везде текстом, а не десятком кнопок. У мастера руки в геле, и «напишите
цену» она осилит быстрее, чем выбор из выпадающего списка на телефоне.
"""

from datetime import UTC, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.db import repo
from app.db.models import Master, Service
from app.domain import fmt
from app.domain.parsing import (
    hours_to_intervals,
    intervals_to_hours,
    parse_date_range,
    parse_minutes,
    parse_money,
)
from app.logging_setup import get_logger
from app.texts import ru

log = get_logger(__name__)
router = Router(name="master_edit")


class EditService(StatesGroup):
    price = State()
    duration = State()
    buffer = State()
    cycle = State()
    description = State()


class NewService(StatesGroup):
    title = State()
    price = State()
    duration = State()


class EditHours(StatesGroup):
    grid = State()


class AddTimeOff(StatesGroup):
    value = State()


class EditNote(StatesGroup):
    value = State()


async def _master(message_or_call, session: AsyncSession) -> Master | None:
    return await repo.master_by_tg(session, message_or_call.from_user.id)


# ---------------------------------------------------------------- прайс


@router.message(Command("prices"))
async def cmd_prices(message: Message, session: AsyncSession) -> None:
    master = await _master(message, session)
    if master is None:
        return
    services = await repo.all_services(session, master.id)
    await message.answer(ru.PRICES_HEAD_EDIT, reply_markup=kb.services_admin(services))


@router.callback_query(F.data == "svlist")
async def show_prices(call: CallbackQuery, session: AsyncSession) -> None:
    master = await _master(call, session)
    if master is None:
        return
    services = await repo.all_services(session, master.id)
    await call.message.edit_text(
        ru.PRICES_HEAD_EDIT, reply_markup=kb.services_admin(services)
    )
    await call.answer()


@router.callback_query(F.data.startswith("sv:"))
async def show_service(call: CallbackQuery, session: AsyncSession) -> None:
    master = await _master(call, session)
    service = await _own_service(call, session, master)
    if service is None:
        return
    await call.message.edit_text(
        _service_card(service), reply_markup=kb.service_card(service)
    )
    await call.answer()


def _service_card(service: Service) -> str:
    cycle = (
        ru.SERVICE_CYCLE.format(days=service.cycle_days) if service.cycle_days else ""
    )
    description = (
        ru.SERVICE_DESCRIPTION.format(text=service.description)
        if service.description
        else ru.SERVICE_NO_DESCRIPTION
    )
    return ru.SERVICE_CARD.format(
        title=service.title,
        price=fmt.money(service.price),
        duration=fmt.duration(service.duration_min),
        buffer=service.buffer_min,
        cycle=cycle,
        description=description,
        state="" if service.is_active else ru.SERVICE_HIDDEN,
    )


async def _own_service(
    call: CallbackQuery, session: AsyncSession, master: Master | None
) -> Service | None:
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return None
    service = await repo.service_of_master(session, master.id, int(call.data.split(":")[1]))
    if service is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return None
    return service


@router.callback_query(F.data.startswith("svp:"))
async def ask_price(call: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    service = await _own_service(call, session, await _master(call, session))
    if service is None:
        return
    await state.set_state(EditService.price)
    await state.update_data(service_id=service.id)
    await call.message.answer(ru.ASK_PRICE.format(title=service.title))
    await call.answer()


@router.message(EditService.price, F.text)
async def save_price(message: Message, session: AsyncSession, state: FSMContext) -> None:
    value = parse_money(message.text)
    if value is None:
        await message.answer(ru.ASK_PRICE_AGAIN)
        return

    data = await state.get_data()
    master = await _master(message, session)
    service = await repo.service_of_master(session, master.id, data["service_id"])
    if service is None:
        await state.clear()
        return

    service.price = value
    await session.flush()
    await state.clear()
    await message.answer(_service_card(service), reply_markup=kb.service_card(service))


@router.callback_query(F.data.startswith("svd:"))
async def ask_duration(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    service = await _own_service(call, session, await _master(call, session))
    if service is None:
        return
    await state.set_state(EditService.duration)
    await state.update_data(service_id=service.id)
    await call.message.answer(ru.ASK_DURATION.format(title=service.title))
    await call.answer()


@router.message(EditService.duration, F.text)
async def save_duration(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    minutes = parse_minutes(message.text)
    if minutes is None:
        await message.answer(ru.ASK_DURATION_AGAIN)
        return

    data = await state.get_data()
    master = await _master(message, session)
    service = await repo.service_of_master(session, master.id, data["service_id"])
    if service is None:
        await state.clear()
        return

    service.duration_min = minutes
    await session.flush()
    await state.clear()
    await message.answer(_service_card(service), reply_markup=kb.service_card(service))


@router.callback_query(F.data.startswith("svb:"))
async def ask_buffer(call: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    service = await _own_service(call, session, await _master(call, session))
    if service is None:
        return
    await state.set_state(EditService.buffer)
    await state.update_data(service_id=service.id)
    await call.message.answer(ru.ASK_BUFFER.format(title=service.title))
    await call.answer()


@router.message(EditService.buffer, F.text)
async def save_buffer(message: Message, session: AsyncSession, state: FSMContext) -> None:
    minutes = parse_minutes(message.text) if message.text.strip() != "0" else 0
    if minutes is None:
        await message.answer(ru.ASK_DURATION_AGAIN)
        return

    service = await _service_from_state(message, session, state)
    if service is None:
        return
    service.buffer_min = minutes
    await _finish_edit(message, session, state, service)


@router.callback_query(F.data.startswith("svc:"))
async def ask_cycle(call: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    service = await _own_service(call, session, await _master(call, session))
    if service is None:
        return
    await state.set_state(EditService.cycle)
    await state.update_data(service_id=service.id)
    await call.message.answer(ru.ASK_CYCLE.format(title=service.title))
    await call.answer()


@router.message(EditService.cycle, F.text)
async def save_cycle(message: Message, session: AsyncSession, state: FSMContext) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) > 365:
        await message.answer(ru.ASK_CYCLE_AGAIN)
        return

    service = await _service_from_state(message, session, state)
    if service is None:
        return
    # Ноль означает «звать не надо» — реактивация по этой услуге выключается.
    service.cycle_days = int(raw) or None
    await _finish_edit(message, session, state, service)


@router.callback_query(F.data.startswith("svt:"))
async def ask_description(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    service = await _own_service(call, session, await _master(call, session))
    if service is None:
        return
    await state.set_state(EditService.description)
    await state.update_data(service_id=service.id)
    await call.message.answer(ru.ASK_DESCRIPTION.format(title=service.title))
    await call.answer()


@router.message(EditService.description, F.text)
async def save_description(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    service = await _service_from_state(message, session, state)
    if service is None:
        return
    raw = message.text.strip()
    service.description = None if raw in {"-", "—"} else raw[:500]
    await _finish_edit(message, session, state, service)


async def _service_from_state(
    message: Message, session: AsyncSession, state: FSMContext
) -> Service | None:
    """Идентификатор берём из состояния и всё равно сверяем с владельцем."""
    data = await state.get_data()
    master = await _master(message, session)
    if master is None:
        await state.clear()
        return None
    service = await repo.service_of_master(session, master.id, data["service_id"])
    if service is None:
        await state.clear()
    return service


async def _finish_edit(
    message: Message, session: AsyncSession, state: FSMContext, service: Service
) -> None:
    await session.flush()
    await state.clear()
    await message.answer(_service_card(service), reply_markup=kb.service_card(service))


@router.callback_query(F.data.startswith("svx:"))
async def toggle_service(call: CallbackQuery, session: AsyncSession) -> None:
    """Скрываем, а не удаляем: у скрытой услуги остаётся история записей."""
    service = await _own_service(call, session, await _master(call, session))
    if service is None:
        return
    service.is_active = not service.is_active
    await session.flush()
    await call.message.edit_text(
        _service_card(service), reply_markup=kb.service_card(service)
    )
    await call.answer(ru.SERVICE_SHOWN if service.is_active else ru.SERVICE_HIDDEN_DONE)


@router.callback_query(F.data == "svnew")
async def ask_new_title(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(NewService.title)
    await call.message.answer(ru.ASK_NEW_TITLE)
    await call.answer()


@router.message(NewService.title, F.text)
async def save_new_title(message: Message, state: FSMContext) -> None:
    await state.update_data(title=message.text.strip()[:120])
    await state.set_state(NewService.price)
    await message.answer(ru.ASK_NEW_PRICE)


@router.message(NewService.price, F.text)
async def save_new_price(message: Message, state: FSMContext) -> None:
    value = parse_money(message.text)
    if value is None:
        await message.answer(ru.ASK_PRICE_AGAIN)
        return
    await state.update_data(price=str(value))
    await state.set_state(NewService.duration)
    await message.answer(ru.ASK_NEW_DURATION)


@router.message(NewService.duration, F.text)
async def save_new_service(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    minutes = parse_minutes(message.text)
    if minutes is None:
        await message.answer(ru.ASK_DURATION_AGAIN)
        return

    data = await state.get_data()
    master = await _master(message, session)
    existing = await repo.all_services(session, master.id)

    service = Service(
        master_id=master.id,
        title=data["title"],
        price=Decimal(data["price"]),
        duration_min=minutes,
        buffer_min=15,
        is_active=True,
        sort_order=len(existing),
    )
    session.add(service)
    await session.flush()
    await state.clear()

    await message.answer(ru.SERVICE_CREATED, reply_markup=kb.service_card(service))
    log.info("service_created", master_id=master.id, service_id=service.id)


# ---------------------------------------------------------------- часы


@router.message(Command("hours"))
async def cmd_hours(message: Message, session: AsyncSession) -> None:
    master = await _master(message, session)
    if master is None:
        return
    await message.answer(
        await _hours_text(session, master), reply_markup=kb.hours_admin()
    )


@router.callback_query(F.data == "hlist")
async def show_hours(call: CallbackQuery, session: AsyncSession) -> None:
    master = await _master(call, session)
    if master is None:
        return
    await call.message.edit_text(
        await _hours_text(session, master), reply_markup=kb.hours_admin()
    )
    await call.answer()


async def _hours_text(session: AsyncSession, master: Master) -> str:
    hours = await repo.working_hours_map(session, master.id)
    text = ru.HOURS_HEAD
    for weekday in range(7):
        label = fmt.WEEKDAYS_FULL[weekday].capitalize()
        intervals = hours.get(weekday)
        if intervals:
            joined = ", ".join(
                f"{s.strftime('%H:%M')}–{e.strftime('%H:%M')}" for s, e in intervals
            )
            text += ru.HOURS_ROW.format(day=label, hours=joined)
        else:
            text += ru.HOURS_OFF.format(day=label)
    return text + ru.HOURS_EDIT_HINT


@router.callback_query(F.data.startswith("hd:"))
async def open_hours_grid(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    weekday = int(call.data.split(":")[1])
    hours_map = await repo.working_hours_map(session, master.id)
    selected = intervals_to_hours(hours_map.get(weekday, []))

    await state.set_state(EditHours.grid)
    await state.update_data(hours=sorted(selected))
    await call.message.edit_text(
        _grid_text(weekday, selected), reply_markup=kb.hours_grid(weekday, selected)
    )
    await call.answer()


def _grid_text(weekday: int, selected: set[int]) -> str:
    intervals = hours_to_intervals(selected)
    current = (
        ", ".join(f"{s.strftime('%H:%M')}–{e.strftime('%H:%M')}" for s, e in intervals)
        if intervals
        else ru.HOURS_GRID_OFF
    )
    return ru.HOURS_GRID.format(
        day=fmt.WEEKDAYS_FULL[weekday].capitalize(), current=current
    )


@router.callback_query(EditHours.grid, F.data.startswith("hh:"))
async def toggle_hour(call: CallbackQuery, state: FSMContext) -> None:
    _, weekday, hour = call.data.split(":")
    weekday, hour = int(weekday), int(hour)

    data = await state.get_data()
    selected = set(data.get("hours", []))
    selected.symmetric_difference_update({hour})
    await state.update_data(hours=sorted(selected))

    await call.message.edit_text(
        _grid_text(weekday, selected), reply_markup=kb.hours_grid(weekday, selected)
    )
    await call.answer()


@router.callback_query(EditHours.grid, F.data.startswith("hall:"))
async def select_whole_day(call: CallbackQuery, state: FSMContext) -> None:
    weekday = int(call.data.split(":")[1])
    selected = set(range(10, 20))
    await state.update_data(hours=sorted(selected))
    await call.message.edit_text(
        _grid_text(weekday, selected), reply_markup=kb.hours_grid(weekday, selected)
    )
    await call.answer()


@router.callback_query(EditHours.grid, F.data.startswith("hoff:"))
async def select_day_off(call: CallbackQuery, state: FSMContext) -> None:
    weekday = int(call.data.split(":")[1])
    await state.update_data(hours=[])
    await call.message.edit_text(
        _grid_text(weekday, set()), reply_markup=kb.hours_grid(weekday, set())
    )
    await call.answer()


@router.callback_query(EditHours.grid, F.data.startswith("hsave:"))
async def save_hours_grid(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    weekday = int(call.data.split(":")[1])
    data = await state.get_data()
    selected = set(data.get("hours", []))
    intervals = hours_to_intervals(selected)

    await repo.replace_working_hours(session, master.id, weekday, intervals)
    await state.clear()

    day = fmt.WEEKDAYS_FULL[weekday].capitalize()
    if intervals:
        joined = ", ".join(
            f"{s.strftime('%H:%M')}–{e.strftime('%H:%M')}" for s, e in intervals
        )
        await call.answer(ru.HOURS_SAVED.format(day=day, hours=joined))
    else:
        await call.answer(ru.HOURS_SAVED_OFF.format(day=day))

    await call.message.edit_text(
        await _hours_text(session, master), reply_markup=kb.hours_admin()
    )
    log.info("hours_changed", master_id=master.id, weekday=weekday, blocks=len(intervals))


# ---------------------------------------------------------------- выходные


@router.message(Command("off"))
async def cmd_time_off(message: Message, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(message, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    upcoming = await repo.upcoming_time_off(session, master.id, datetime.now(UTC))
    text = ru.TIME_OFF_HEAD
    for entry in upcoming:
        start = entry.starts_at.astimezone(tz).date()
        end = (entry.ends_at.astimezone(tz)).date()
        text += ru.TIME_OFF_ROW.format(
            period=fmt.day_full(start)
            if start == end
            else f"{fmt.day_full(start)} — {fmt.day_full(end)}"
        )
    if not upcoming:
        text += ru.TIME_OFF_EMPTY

    await state.set_state(AddTimeOff.value)
    await message.answer(text + ru.ASK_TIME_OFF)


@router.message(AddTimeOff.value, F.text)
async def save_time_off(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(message, session)
    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()

    parsed = parse_date_range(message.text, today)
    if parsed is None:
        await message.answer(ru.ASK_TIME_OFF_AGAIN)
        return

    start, end = parsed
    starts_at = datetime.combine(start, time.min, tzinfo=tz).astimezone(UTC)
    ends_at = datetime.combine(end, time.max, tzinfo=tz).astimezone(UTC)

    await repo.add_time_off(session, master.id, starts_at, ends_at, "выходной")
    await state.clear()

    period = (
        fmt.day_full(start) if start == end else f"{fmt.day_full(start)} — {fmt.day_full(end)}"
    )
    await message.answer(ru.TIME_OFF_ADDED.format(period=period))
    log.info("time_off_added", master_id=master.id, start=str(start), end=str(end))


# ---------------------------------------------------------------- клиенты


@router.message(Command("clients"))
async def cmd_clients(message: Message, session: AsyncSession) -> None:
    master = await _master(message, session)
    if master is None:
        return
    rows = await repo.master_clients(session, master.id)
    if not rows:
        await message.answer(ru.CLIENTS_EMPTY)
        return
    await message.answer(
        ru.CLIENTS_HEAD.format(count=len(rows)), reply_markup=kb.clients_list(rows)
    )


@router.callback_query(F.data == "cllist")
async def show_clients(call: CallbackQuery, session: AsyncSession) -> None:
    master = await _master(call, session)
    if master is None:
        return
    rows = await repo.master_clients(session, master.id)
    await call.message.edit_text(
        ru.CLIENTS_HEAD.format(count=len(rows)), reply_markup=kb.clients_list(rows)
    )
    await call.answer()


@router.callback_query(F.data.startswith("cl:"))
async def show_client(call: CallbackQuery, session: AsyncSession) -> None:
    master = await _master(call, session)
    if master is None:
        return
    client_id = int(call.data.split(":")[1])
    link = await repo.link_of(session, master.id, client_id)
    if link is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    await call.message.edit_text(
        await _client_card(session, master, client_id, link),
        reply_markup=kb.client_card(client_id),
    )
    await call.answer()


async def _client_card(session: AsyncSession, master: Master, client_id: int, link) -> str:
    from app.db.models import Client

    client = await session.get(Client, client_id)
    visits, revenue, last = await repo.client_stats(session, master.id, client_id)
    now = datetime.now(UTC)

    text = ru.CLIENT_CARD.format(
        name=client.name if client else "—",
        visits=f"{visits} {fmt.plural(visits, 'визит', 'визита', 'визитов')}",
        revenue=fmt.money(revenue),
        avg=fmt.money(revenue / visits) if visits else "—",
        no_shows=link.no_show_count,
    )
    if last is not None:
        text += ru.CLIENT_LAST_VISIT.format(
            when=fmt.day_full(last.astimezone(ZoneInfo(master.tz)).date()),
            ago=fmt.days_ago(last, now),
        )
    if link.notes:
        text += ru.CLIENT_NOTE.format(note=link.notes)
    return text


@router.callback_query(F.data.startswith("cln:"))
async def ask_note(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(EditNote.value)
    await state.update_data(client_id=int(call.data.split(":")[1]))
    await call.message.answer(ru.ASK_NOTE)
    await call.answer()


@router.message(EditNote.value, F.text)
async def save_note(message: Message, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    master = await _master(message, session)
    link = await repo.link_of(session, master.id, data["client_id"])
    if link is None:
        await state.clear()
        return

    link.notes = message.text.strip()[:1000]
    await session.flush()
    await state.clear()

    await message.answer(
        await _client_card(session, master, data["client_id"], link),
        reply_markup=kb.client_card(data["client_id"]),
    )
