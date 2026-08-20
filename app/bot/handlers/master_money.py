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
from app.domain.parsing import parse_money, parse_past_range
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
    date = State()
    period = State()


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


#: Сколько дней назад заглядываем в поисках незакрытых.
CLOSE_LOOKBACK_DAYS = 7


@router.message(Command("close"))
async def cmd_close(message: Message, session: AsyncSession, state: FSMContext) -> None:
    """Экран выбора: какой день закрывать или за какой отрезок считать.

    Раньше команда молча бралась за сегодня. Но закрывают вечером, а
    вспоминают наутро — и вчерашний день оставался незакрытым навсегда,
    утягивая за собой выручку и данные о неявках.
    """
    master = await _master(message, session)
    if master is None:
        return

    await state.clear()
    await message.answer(
        ru.CLOSE_MENU, reply_markup=await _close_menu(session, master)
    )


async def _close_menu(session: AsyncSession, master: Master):
    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    first = today - timedelta(days=CLOSE_LOOKBACK_DAYS)
    overview = await repo.days_overview(session, master.id, first, today)

    rows = []
    for back in range(CLOSE_LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        count, closed = overview.get(day, (0, False))
        # Сегодня и вчера показываем всегда — за ними приходят чаще всего.
        # Дальше только то, что забыли закрыть: длинный список бесполезен.
        if back > 1 and (closed or not count):
            continue
        if count or back <= 1:
            rows.append((day, count, closed))
    return kb.close_menu(rows, today)


@router.callback_query(F.data.startswith("clday:"))
async def pick_day(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    day = fmt.from_epoch_day(int(call.data.split(":")[1]))
    await _open_closing(call.message, session, master, day, state, edit=True)
    await call.answer()


@router.callback_query(F.data == "clother")
async def ask_other_date(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(DayClosing.date)
    await call.message.edit_text(ru.CLOSE_ASK_DATE)
    await call.answer()


@router.message(DayClosing.date, F.text)
async def got_other_date(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(message, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    parsed = parse_past_range(message.text, today)
    if parsed is None:
        await message.answer(ru.CLOSE_DATE_UNKNOWN)
        return

    day = parsed[0]
    if day > today:
        await message.answer(ru.CLOSE_DAY_AHEAD)
        return

    await _open_closing(message, session, master, day, state)


async def _open_closing(
    message: Message,
    session: AsyncSession,
    master: Master,
    day,
    state: FSMContext,
    *,
    edit: bool = False,
) -> None:
    tz = ZoneInfo(master.tz)
    bookings = await repo.bookings_of_day(session, master.id, day)
    send = message.edit_text if edit else message.answer

    if not bookings:
        await state.clear()
        await send(ru.CLOSE_EMPTY.format(day=fmt.day_full(day)))
        return

    # По умолчанию отмечены все: обычный день проходит без неявок,
    # и мастеру остаётся снять галочку с того, кто не дошёл.
    attended = {b.id.hex for b in bookings}
    await state.set_state(DayClosing.picking)
    await state.update_data(day=fmt.epoch_day(day), attended=sorted(attended))

    await send(
        ru.CLOSE_ASK.format(day=fmt.day_full(day)),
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


# ---------------------------------------------------------------- итог за период


@router.callback_query(F.data.startswith("clsum:"))
async def pick_period(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    what = call.data.split(":")[1]
    if what == "own":
        await state.set_state(DayClosing.period)
        await call.message.edit_text(ru.ASK_PERIOD)
        await call.answer()
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    first = today - timedelta(days=6 if what == "w" else 29)
    await call.message.edit_text(
        await _period_report(session, master, first, today)
    )
    await call.answer()


@router.message(DayClosing.period, F.text)
async def got_period(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(message, session)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    parsed = parse_past_range(message.text, today)
    if parsed is None:
        await message.answer(ru.PERIOD_UNKNOWN)
        return

    await state.clear()
    first, last = parsed
    # Считать вперёд нечего: будущие записи — это план, а не выручка.
    await message.answer(await _period_report(session, master, first, min(last, today)))


async def _period_report(session: AsyncSession, master: Master, first, last) -> str:
    summary = await money_service.period_summary(session, master, first, last)
    period = (
        fmt.day_full(first)
        if first == last
        else f"{fmt.day_full(first)} — {fmt.day_full(last)}"
    )

    if not summary.visits:
        return ru.PERIOD_EMPTY.format(period=period)

    text = ru.PERIOD_HEAD.format(period=period) + ru.PERIOD_BODY.format(
        revenue=fmt.money(summary.revenue),
        visits=summary.visits,
        average=fmt.money(summary.average),
        per_day=fmt.money(summary.per_day),
    )

    if summary.unpaid > 0:
        text += ru.PERIOD_UNPAID.format(unpaid=fmt.money(summary.unpaid))
    if summary.no_shows or summary.cancelled:
        text += ru.PERIOD_LOSSES.format(
            no_shows=summary.no_shows, cancelled=summary.cancelled
        )

    # Незакрытый день выглядит как день без выручки. Лучше сказать прямо,
    # чем оставить мастера гадать, почему цифра меньше ожидаемой.
    span = (last - first).days + 1
    if summary.days_closed < span:
        text += ru.PERIOD_NOT_CLOSED.format(closed=summary.days_closed, total=span)

    if summary.by_source:
        text += ru.PERIOD_SOURCES
        for source, count, total in summary.by_source:
            text += ru.PERIOD_SOURCE_ROW.format(
                name=ru.SOURCE_TITLES.get(source, source),
                count=count,
                total=fmt.money(total),
            )
    return text
