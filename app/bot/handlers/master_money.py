"""Закрытие дня и план-факт.

Закрытие дня — самый важный экран продукта. Он занимает тридцать секунд и
даёт сразу три вещи: свежее расписание, факт оплат и данные о неявках.
Без него база протухает за две недели, и напоминания с реактивацией
начинают звонить не тем людям.
"""

from datetime import UTC, datetime, timedelta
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
from app.db.enums import PaymentMethod
from app.db.models import Master
from app.domain import fmt
from app.domain.parsing import parse_money
from app.logging_setup import get_logger
from app.services import money as money_service
from app.texts import ru

log = get_logger(__name__)
router = Router(name="master_money")

BAR_WIDTH = 20
STATUS_WORDS = {
    "ahead": ru.STATUS_AHEAD,
    "on_track": ru.STATUS_ON_TRACK,
    "behind": ru.STATUS_BEHIND,
}


class DayClosing(StatesGroup):
    picking = State()


class PlanEdit(StatesGroup):
    value = State()


async def _master(event, session: AsyncSession) -> Master | None:
    return await repo.master_by_tg(session, event.from_user.id)


async def _client_names(session: AsyncSession, bookings) -> dict[int, str]:
    """Имена одним запросом: закрытие дня перебирает все записи подряд."""
    _services, clients = await repo.bookings_with_details(session, list(bookings))
    return {
        booking.client_id: (
            clients[booking.client_id].name
            if booking.client_id in clients
            else "—"
        )
        for booking in bookings
    }


# ---------------------------------------------------------------- закрытие дня


@router.message(Command("close"))
async def cmd_close(message: Message, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(message, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    bookings = await repo.bookings_of_day(session, master.id, today)

    if not bookings:
        await message.answer(ru.CLOSE_EMPTY.format(day=fmt.day_full(today)))
        return

    # По умолчанию отмечены все: обычный день проходит без неявок,
    # и мастеру остаётся снять галочку с того, кто не дошёл.
    attended = {b.id.hex for b in bookings}
    await state.set_state(DayClosing.picking)
    await state.update_data(day=fmt.epoch_day(today), attended=sorted(attended))

    await message.answer(
        ru.CLOSE_ASK.format(day=fmt.day_full(today)),
        reply_markup=kb.day_closing(
            bookings, attended, await _client_names(session, bookings), tz
        ),
    )


@router.callback_query(DayClosing.picking, F.data.startswith("cls:"))
async def toggle_attendance(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    data = await state.get_data()
    tz = ZoneInfo(master.tz)
    day = fmt.from_epoch_day(data["day"])

    attended = set(data["attended"])
    key = call.data.split(":")[1]
    attended.symmetric_difference_update({key})
    await state.update_data(attended=sorted(attended))

    bookings = await repo.bookings_of_day(session, master.id, day)
    await call.message.edit_reply_markup(
        reply_markup=kb.day_closing(
            bookings, attended, await _client_names(session, bookings), tz
        )
    )
    await call.answer()


@router.callback_query(DayClosing.picking, F.data == "clsave")
async def ask_payment(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    data = await state.get_data()
    day = fmt.from_epoch_day(data["day"])
    attended = set(data["attended"])

    bookings = await repo.bookings_of_day(session, master.id, day)
    total = sum(
        (Decimal(b.total_due) for b in bookings if b.id.hex in attended), Decimal(0)
    )

    if not attended:
        await call.message.edit_text(ru.CLOSE_NO_VISITS, reply_markup=kb.payment_method())
        await call.answer()
        return

    await call.message.edit_text(
        ru.CLOSE_ASK_PAYMENT.format(visits=len(attended), total=fmt.money(total)),
        reply_markup=kb.payment_method(),
    )
    await call.answer()


@router.callback_query(DayClosing.picking, F.data.startswith("pay:"))
async def finish_closing(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    data = await state.get_data()
    day = fmt.from_epoch_day(data["day"])
    attended_hex = set(data["attended"])
    bookings = await repo.bookings_of_day(session, master.id, day)
    attended_ids = {b.id for b in bookings if b.id.hex in attended_hex}

    choice = call.data.split(":")[1]
    method = {
        "transfer": PaymentMethod.transfer,
        "cash": PaymentMethod.cash,
    }.get(choice)

    result = await money_service.close_day(
        session,
        master=master,
        business_date=day,
        attended=attended_ids,
        method=method,
    )
    await state.clear()

    text = ru.CLOSE_DONE.format(
        revenue=fmt.money(result.revenue),
        visits=f"{result.visits} {fmt.plural(result.visits, 'визит', 'визита', 'визитов')}",
        no_shows=f"{result.no_shows} {fmt.plural(result.no_shows, 'неявка', 'неявки', 'неявок')}",
    )
    if result.unpaid > 0:
        text += ru.CLOSE_UNPAID.format(amount=fmt.money(result.unpaid))

    await call.message.edit_text(text)
    await call.answer()

    await _send_money(call.message, session, master)
    log.info(
        "day_closed",
        master_id=master.id,
        date=str(day),
        visits=result.visits,
        no_shows=result.no_shows,
    )


# ---------------------------------------------------------------- план-факт


@router.message(Command("money"))
async def cmd_money(message: Message, session: AsyncSession) -> None:
    master = await _master(message, session)
    if master is None:
        return
    await _send_money(message, session, master)


async def _send_money(message: Message, session: AsyncSession, master: Master) -> None:
    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    pf = await money_service.plan_fact(session, master, today=today)
    month = f"{fmt.MONTHS_GENITIVE[today.month - 1].capitalize()}"

    if pf.target <= 0:
        await message.answer(
            ru.MONEY_NO_PLAN.format(
                month=month, fact=fmt.money(pf.fact), booked=fmt.money(pf.booked)
            ),
            reply_markup=kb.money_screen(),
        )
        return

    if pf.gap > 0 and not pf.reachable:
        # Честнее предложить пересмотреть план, чем звать заполнить 76 окон.
        gap_line = ru.MONEY_UNREACHABLE.format(
            gap=fmt.money(pf.gap), days=pf.days_left
        )
    elif pf.gap > 0 and pf.slots_needed:
        gap_line = ru.MONEY_GAP.format(
            gap=fmt.money(pf.gap), slots=fmt.slots_word(pf.slots_needed)
        )
    else:
        gap_line = ru.MONEY_ON_TARGET

    text = ru.MONEY.format(
        month=month,
        status=STATUS_WORDS[pf.status],
        fact=fmt.money(pf.fact),
        target=fmt.money(pf.target),
        bar=_bar(pf.done_pct),
        booked=fmt.money(pf.booked),
        forecast=fmt.money(pf.forecast),
        gap_line=gap_line,
        days_left=pf.days_left,
    )
    if pf.unpaid > 0:
        text += ru.MONEY_UNPAID.format(amount=fmt.money(pf.unpaid))

    await message.answer(text, reply_markup=kb.money_screen())


def _bar(percent: int) -> str:
    filled = round(BAR_WIDTH * percent / 100)
    return "▓" * filled + "░" * (BAR_WIDTH - filled) + f"  {percent}%"


@router.callback_query(F.data == "msrc")
async def show_sources(call: CallbackQuery, session: AsyncSession) -> None:
    master = await _master(call, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    first, last = money_service.month_bounds(today)
    rows = await money_service.revenue_by_source(session, master, first, last)

    month = fmt.MONTHS_GENITIVE[today.month - 1]
    text = ru.SOURCES_HEAD.format(month=month)
    if not rows:
        text += ru.SOURCES_EMPTY
    else:
        total = Decimal(0)
        for source, count, amount in rows:
            text += ru.SOURCES_ROW.format(
                title=ru.SOURCE_TITLES.get(str(source), str(source)),
                count=count,
                total=fmt.money(amount),
            )
            total += amount
        text += ru.SOURCES_TOTAL.format(total=fmt.money(total))

    await call.message.answer(text)
    await call.answer()


@router.callback_query(F.data == "mplan")
async def ask_plan(call: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(call, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    suggested = await money_service.suggest_plan(session, master, today)

    await state.set_state(PlanEdit.value)
    await state.update_data(suggested=str(suggested))
    await call.message.answer(
        ru.ASK_PLAN.format(
            month=fmt.MONTHS_GENITIVE[today.month - 1],
            suggested=fmt.money(suggested),
        )
    )
    await call.answer()


@router.message(Command("plan"))
async def cmd_plan(message: Message, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(message, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    suggested = await money_service.suggest_plan(session, master, today)

    await state.set_state(PlanEdit.value)
    await state.update_data(suggested=str(suggested))
    await message.answer(
        ru.ASK_PLAN.format(
            month=fmt.MONTHS_GENITIVE[today.month - 1],
            suggested=fmt.money(suggested),
        )
    )


@router.message(PlanEdit.value, F.text)
async def save_plan(message: Message, session: AsyncSession, state: FSMContext) -> None:
    value = parse_money(message.text)
    if value is None or value <= 0:
        await message.answer(ru.ASK_PLAN_AGAIN)
        return

    master = await _master(message, session)
    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    first, _ = money_service.month_bounds(today)

    await money_service.set_plan(session, master, first, value)
    await state.clear()

    await message.answer(
        ru.PLAN_SET.format(
            month=fmt.MONTHS_GENITIVE[today.month - 1], target=fmt.money(value)
        )
    )
    await _send_money(message, session, master)
    log.info("plan_set", master_id=master.id, target=str(value))


@router.message(Command("yesterday"))
async def cmd_close_yesterday(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    """Вчерашний день закрывают чаще, чем кажется: вечером не до бота."""
    master = await _master(message, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    day = datetime.now(UTC).astimezone(tz).date() - timedelta(days=1)
    bookings = await repo.bookings_of_day(session, master.id, day)
    if not bookings:
        await message.answer(ru.CLOSE_EMPTY.format(day=fmt.day_full(day)))
        return

    attended = {b.id.hex for b in bookings}
    await state.set_state(DayClosing.picking)
    await state.update_data(day=fmt.epoch_day(day), attended=sorted(attended))
    await message.answer(
        ru.CLOSE_ASK.format(day=fmt.day_full(day)),
        reply_markup=kb.day_closing(
            bookings, attended, await _client_names(session, bookings), tz
        ),
    )
