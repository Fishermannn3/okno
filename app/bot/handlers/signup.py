"""Самостоятельное подключение мастера и её профиль.

Никаких кодов приглашения и переписки с нами: мастер находит бота, читает,
что он делает, и за две минуты получает рабочую ссылку для клиенток. Всё
внутри Telegram — устанавливать и заводить аккаунты негде и незачем.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import commands
from app.bot import keyboards as kb
from app.config import settings
from app.db import repo
from app.db.models import Master
from app.domain import fmt
from app.domain.deeplink import master_link
from app.domain.presets import NICHES, timezone_for_city
from app.logging_setup import get_logger
from app.services import onboarding, subscription
from app.texts import ru

log = get_logger(__name__)
router = Router(name="signup")


class Signup(StatesGroup):
    name = State()
    city = State()
    niche = State()
    address = State()


class ProfileEdit(StatesGroup):
    value = State()


def link_for(slug: str) -> str:
    return master_link(settings.bot_username, slug)


def profile_text(master: Master) -> str:
    return ru.PROFILE.format(
        name=master.name,
        city=master.city or ru.PROFILE_EMPTY,
        tz=master.tz,
        address=master.address or ru.PROFILE_EMPTY,
        directions=master.directions or ru.PROFILE_EMPTY,
        phone=master.phone or ru.PROFILE_EMPTY,
        link=link_for(master.slug),
    )


# ---------------------------------------------------------------- витрина


@router.callback_query(F.data == "who:client")
async def who_client(call: CallbackQuery) -> None:
    await call.message.edit_text(ru.START_NO_MASTER)
    await call.answer()


@router.callback_query(F.data == "who:master")
async def who_master(call: CallbackQuery, session: AsyncSession) -> None:
    existing = await repo.master_by_tg(session, call.from_user.id)
    if existing is not None:
        await call.message.edit_text(ru.MASTER_ALREADY.format(link=link_for(existing.slug)))
        await call.answer()
        return

    await call.message.edit_text(
        ru.PITCH.format(days=settings.trial_days),
        reply_markup=kb.pitch(settings.trial_days),
    )
    await call.answer()


@router.callback_query(F.data == "signup")
async def start_signup(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    existing = await repo.master_by_tg(session, call.from_user.id)
    if existing is not None:
        await call.message.edit_text(ru.MASTER_ALREADY.format(link=link_for(existing.slug)))
        await call.answer()
        return

    await state.set_state(Signup.name)
    await call.message.answer(ru.ONBOARD_NAME)
    await call.answer()


@router.message(Signup.name, F.text)
async def signup_name(message: Message, state: FSMContext) -> None:
    await state.update_data(name=message.text.strip()[:120])
    await state.set_state(Signup.city)
    await message.answer(ru.ONBOARD_CITY)


@router.message(Signup.city, F.text)
async def signup_city(message: Message, state: FSMContext) -> None:
    await state.update_data(city=message.text.strip()[:120])
    await state.set_state(Signup.niche)
    await message.answer(
        ru.ONBOARD_NICHE,
        reply_markup=kb.niches([(n.code, n.title) for n in NICHES.values()]),
    )


@router.callback_query(Signup.niche, F.data.startswith("niche:"))
async def signup_niche(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    code = call.data.split(":")[1]
    if code not in NICHES:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    data = await state.get_data()
    master = await onboarding.create_master(
        session,
        tg_user_id=call.from_user.id,
        name=data.get("name", call.from_user.full_name),
        city=data.get("city", ""),
        niche_code=code,
    )

    await state.set_state(Signup.address)
    await state.update_data(master_id=master.id)
    await call.message.edit_text(ru.ONBOARD_NICHE + " ✓")
    await call.message.answer(ru.ASK_ADDRESS)
    await call.answer()

    log.info("master_signed_up", master_id=master.id, slug=master.slug, tz=master.tz)
    await commands.apply_for_master(call.bot, master.tg_user_id)
    await _tell_admins(call.bot, master)


@router.message(Signup.address, Command("skip"))
async def signup_skip_address(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    await message.answer(ru.ADDRESS_SKIPPED)
    await _finish_signup(message, session, state)


@router.message(Signup.address, F.text)
async def signup_address(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    data = await state.get_data()
    master = await session.get(Master, data["master_id"])
    if master is not None:
        master.address = message.text.strip()[:255]
        await session.flush()
    await _finish_signup(message, session, state)


async def _finish_signup(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    data = await state.get_data()
    master = await session.get(Master, data["master_id"])
    await state.clear()
    if master is None:
        return

    services = await repo.active_services(session, master.id)
    tz = ZoneInfo(master.tz)
    await message.answer(
        ru.TRIAL_STARTED.format(
            name=master.name,
            tz=master.tz,
            services=len(services),
            link=link_for(master.slug),
            until=fmt.day_full(master.plan_until.astimezone(tz).date()),
        )
    )


async def _tell_admins(bot, master: Master) -> None:
    """Владелец должен узнавать о регистрации сразу, а не из отчёта."""
    text = ru.ADMIN_NEW_MASTER.format(
        name=master.name,
        city=master.city or "—",
        niche=master.niche or "—",
        link=link_for(master.slug),
    )
    for admin_id in settings.admins:
        try:
            await bot.send_message(admin_id, text)
        except Exception as exc:  # noqa: BLE001
            log.warning("admin_notify_failed", admin_id=admin_id, error=str(exc))


# ---------------------------------------------------------------- профиль


@router.message(Command("profile"))
async def cmd_profile(message: Message, session: AsyncSession) -> None:
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is None:
        return
    await message.answer(profile_text(master), reply_markup=kb.profile())


@router.callback_query(F.data.startswith("pf:"))
async def profile_action(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await repo.master_by_tg(session, call.from_user.id)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    field = call.data.split(":")[1]
    if field == "sub":
        await call.message.answer(subscription_text(master))
        await call.answer()
        return

    prompts = {
        "name": ru.ASK_PROFILE_NAME,
        "city": ru.ASK_PROFILE_CITY,
        "address": ru.ASK_PROFILE_ADDRESS,
        "directions": ru.ASK_PROFILE_DIRECTIONS,
        "phone": ru.ASK_PROFILE_PHONE,
    }
    if field not in prompts:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    await state.set_state(ProfileEdit.value)
    await state.update_data(field=field)
    await call.message.answer(prompts[field])
    await call.answer()


@router.message(ProfileEdit.value, F.text)
async def profile_save(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    data = await state.get_data()
    master = await repo.master_by_tg(session, message.from_user.id)
    await state.clear()
    if master is None:
        return

    value = message.text.strip()
    field = data["field"]
    limits = {"name": 120, "city": 120, "address": 255, "directions": 500, "phone": 20}
    setattr(master, field, value[: limits[field]])

    if field == "city":
        master.tz = timezone_for_city(value, settings.default_tz)
        await session.flush()
        await message.answer(ru.CITY_CHANGED.format(tz=master.tz))
    else:
        await session.flush()
        await message.answer(ru.PROFILE_SAVED)

    await message.answer(profile_text(master), reply_markup=kb.profile())
    log.info("profile_updated", master_id=master.id, field=field)


# ---------------------------------------------------------------- подписка


def subscription_text(master: Master) -> str:
    now = datetime.now(UTC)
    tz = ZoneInfo(master.tz)

    if subscription.is_active(master, now):
        text = ru.SUB_ACTIVE.format(
            state=ru.SUB_TRIAL_STATE if subscription.is_trial(master) else ru.SUB_PAID_STATE,
            until=fmt.day_full(master.plan_until.astimezone(tz).date()),
            days=subscription.days_left(master, now),
            price=settings.price_month,
        )
    else:
        text = ru.SUB_EXPIRED.format(price=settings.price_month)

    if settings.pay_contact:
        text += ru.SUB_HOW_TO_PAY.format(contact=settings.pay_contact)
    else:
        text += ru.SUB_NO_CONTACT
    return text


@router.message(Command("subscription"))
async def cmd_subscription(message: Message, session: AsyncSession) -> None:
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is None:
        return
    await message.answer(subscription_text(master))


# ---------------------------------------------------------------- админ


@router.message(Command("grant"))
async def cmd_grant(message: Message, session: AsyncSession) -> None:
    if message.from_user.id not in settings.admins:
        return

    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[2].isdigit():
        await message.answer(ru.ADMIN_USAGE)
        return

    master = await repo.master_by_slug(session, parts[1])
    if master is None:
        await message.answer(ru.ADMIN_NOT_FOUND)
        return

    await subscription.extend(session, master, int(parts[2]))
    tz = ZoneInfo(master.tz)
    until = fmt.day_full(master.plan_until.astimezone(tz).date())

    await message.answer(
        ru.ADMIN_GRANTED.format(name=master.name, slug=master.slug, until=until)
    )
    await message.bot.send_message(master.tg_user_id, ru.SUB_EXTENDED.format(until=until))
    log.info("subscription_extended", master_id=master.id, days=int(parts[2]))


@router.message(Command("stats"))
async def cmd_stats(message: Message, session: AsyncSession) -> None:
    if message.from_user.id not in settings.admins:
        return

    now = datetime.now(UTC)
    stats = await repo.platform_stats(session, now)
    revenue = await repo.revenue_processed(session, now - timedelta(days=30))
    await message.answer(ru.ADMIN_STATS.format(**stats, revenue=fmt.money(revenue)))


@router.message(Command("masters"))
async def cmd_masters(message: Message, session: AsyncSession) -> None:
    if message.from_user.id not in settings.admins:
        return

    rows = await repo.all_masters(session)
    text = ru.ADMIN_LIST_HEAD.format(count=len(rows))
    for master, bookings in rows:
        until = (
            fmt.day_full(master.plan_until.astimezone(ZoneInfo(master.tz)).date())
            if master.plan_until
            else "—"
        )
        text += ru.ADMIN_LIST_ROW.format(
            slug=master.slug, name=master.name, until=until, bookings=bookings
        )
    await message.answer(text)
