"""Кабинет мастера: регистрация по коду и просмотр дня.

Правка прайса и часов — следующий этап. Здесь ровно столько, чтобы мастер
завела рабочее место и увидела, что клиентки записываются.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.config import settings
from app.db import repo
from app.db.models import Client, Service
from app.domain import fmt
from app.domain.deeplink import master_link
from app.domain.presets import NICHES
from app.logging_setup import get_logger
from app.services import onboarding
from app.texts import ru

log = get_logger(__name__)
router = Router(name="master")


class MasterSetup(StatesGroup):
    name = State()
    city = State()
    niche = State()


def link_for(slug: str) -> str:
    return master_link(settings.bot_username, slug)


# ---------------------------------------------------------------- регистрация


@router.message(Command("master"))
async def cmd_master(
    message: Message, command: CommandObject, session: AsyncSession, state: FSMContext
) -> None:
    existing = await repo.master_by_tg(session, message.from_user.id)
    if existing is not None:
        await message.answer(ru.MASTER_ALREADY.format(link=link_for(existing.slug)))
        return

    if not settings.master_invite_code:
        await message.answer(ru.MASTER_INVITE_CLOSED)
        return

    if (command.args or "").strip() != settings.master_invite_code:
        await message.answer(ru.MASTER_INVITE_WRONG)
        return

    await state.set_state(MasterSetup.name)
    await message.answer(ru.ONBOARD_NAME)


@router.message(MasterSetup.name, F.text)
async def onboard_name(message: Message, state: FSMContext) -> None:
    await state.update_data(name=message.text.strip()[:120])
    await state.set_state(MasterSetup.city)
    await message.answer(ru.ONBOARD_CITY)


@router.message(MasterSetup.city, F.text)
async def onboard_city(message: Message, state: FSMContext) -> None:
    await state.update_data(city=message.text.strip()[:120])
    await state.set_state(MasterSetup.niche)
    await message.answer(
        ru.ONBOARD_NICHE,
        reply_markup=kb.niches([(n.code, n.title) for n in NICHES.values()]),
    )


@router.callback_query(MasterSetup.niche, F.data.startswith("niche:"))
async def onboard_niche(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    niche_code = call.data.split(":")[1]
    if niche_code not in NICHES:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    data = await state.get_data()
    master = await onboarding.create_master(
        session,
        tg_user_id=call.from_user.id,
        name=data.get("name", call.from_user.full_name),
        city=data.get("city", ""),
        niche_code=niche_code,
    )
    await state.clear()

    services = await repo.active_services(session, master.id)
    await call.message.edit_text(
        ru.ONBOARD_DONE.format(
            name=master.name,
            tz=master.tz,
            services=len(services),
            link=link_for(master.slug),
        )
    )
    await call.answer()
    log.info("master_registered", master_id=master.id, slug=master.slug, tz=master.tz)


# ---------------------------------------------------------------- кабинет


@router.message(Command("link"))
async def cmd_link(message: Message, session: AsyncSession) -> None:
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is None:
        return
    await message.answer(ru.MASTER_LINK.format(link=link_for(master.slug)))


@router.message(Command("menu"))
async def cmd_menu(message: Message, session: AsyncSession) -> None:
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is None:
        return
    await message.answer(ru.MASTER_MENU)


@router.message(Command("today"))
async def cmd_today(message: Message, session: AsyncSession) -> None:
    await _show_day(message, session, offset_days=0)


@router.message(Command("tomorrow"))
async def cmd_tomorrow(message: Message, session: AsyncSession) -> None:
    await _show_day(message, session, offset_days=1)


async def _show_day(message: Message, session: AsyncSession, *, offset_days: int) -> None:
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is None:
        return

    tz = ZoneInfo(master.tz)
    today = datetime.now(UTC).astimezone(tz).date()
    day = today + timedelta(days=offset_days)
    label = fmt.day_label(day, today)

    bookings = await repo.bookings_of_day(session, master.id, day)
    if not bookings:
        await message.answer(ru.DAY_EMPTY.format(day=label))
        return

    text = ru.DAY_HEAD.format(day=label)
    total = Decimal(0)
    for booking in bookings:
        service = await session.get(Service, booking.service_id)
        name = await _client_name(session, booking.client_id)
        text += ru.DAY_ROW.format(
            time=fmt.clock(booking.starts_at, tz),
            client=name,
            service=service.title if service else "—",
            price=fmt.money(booking.total_due),
        )
        total += Decimal(booking.total_due)

    text += ru.DAY_TOTAL.format(
        total=fmt.money(total),
        count=f"{len(bookings)} {fmt.plural(len(bookings), 'запись', 'записи', 'записей')}",
    )
    await message.answer(text)


async def _client_name(session: AsyncSession, client_id: int) -> str:
    client = await session.get(Client, client_id)
    return client.name if client else "—"


@router.message(Command("prices"))
async def cmd_prices(message: Message, session: AsyncSession) -> None:
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is None:
        return
    services = await repo.active_services(session, master.id)
    text = ru.PRICES_HEAD + "".join(kb.price_line(s) for s in services) + ru.PRICES_HINT
    await message.answer(text)


@router.message(Command("hours"))
async def cmd_hours(message: Message, session: AsyncSession) -> None:
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is None:
        return

    hours = await repo.working_hours_map(session, master.id)
    text = ru.HOURS_HEAD
    for weekday in range(7):
        label = fmt.WEEKDAYS_FULL[weekday].capitalize()
        intervals = hours.get(weekday)
        if intervals:
            joined = ", ".join(
                f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}" for start, end in intervals
            )
            text += ru.HOURS_ROW.format(day=label, hours=joined)
        else:
            text += ru.HOURS_OFF.format(day=label)
    await message.answer(text + ru.HOURS_HINT)


__all__ = ["MasterSetup", "link_for", "router"]
