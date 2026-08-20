"""Панель владельца: кто зарегистрировался и чем живёт.

Регистрация — это не результат. Результат — мастер, который завёл адрес,
поправил прайс и к которому записываются. Карточка показывает именно это,
чтобы было видно, кому писать первым.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.config import settings
from app.db import repo
from app.db.models import Master
from app.domain import fmt
from app.domain.deeplink import master_link
from app.logging_setup import get_logger
from app.services import subscription
from app.texts import ru

log = get_logger(__name__)
router = Router(name="admin")

#: Мастер считается живым, если к нему записываются и заполнен адрес.
READY_MARK = "🟢"
PARTIAL_MARK = "🟡"
COLD_MARK = "🔴"

#: Словами продлевать удобнее, чем считать дни в уме.
PERIODS = {"месяц": 30, "month": 30, "год": 365, "year": 365}
FOREVER_WORDS = {"навсегда", "forever", "life"}


def _is_admin(message_or_call) -> bool:
    return message_or_call.from_user.id in settings.admins


def readiness(master, week_bookings: int) -> str:
    if week_bookings > 0 and master.address:
        return READY_MARK
    if week_bookings > 0 or master.address:
        return PARTIAL_MARK
    return COLD_MARK


# ---------------------------------------------------------------- сводка


@router.message(Command("stats"))
async def cmd_stats(message: Message, session: AsyncSession) -> None:
    if not _is_admin(message):
        return

    now = datetime.now(UTC)
    stats = await repo.platform_stats(session, now)
    revenue = await repo.revenue_processed(session, now - timedelta(days=30))
    await message.answer(ru.ADMIN_STATS.format(**stats, revenue=fmt.money(revenue)))


# ---------------------------------------------------------------- список


@router.message(Command("masters"))
async def cmd_masters(message: Message, session: AsyncSession) -> None:
    if not _is_admin(message):
        return
    await _send_list(message, session)


@router.callback_query(F.data == "amlist")
async def back_to_list(call: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(call):
        await call.answer()
        return
    await _send_list(call.message, session, edit=True)
    await call.answer()


async def _send_list(message: Message, session: AsyncSession, *, edit: bool = False) -> None:
    now = datetime.now(UTC)
    rows = await repo.masters_overview(session, now)
    if not rows:
        await message.answer(ru.ADMIN_NO_MASTERS)
        return

    text = ru.ADMIN_LIST_HEAD.format(count=len(rows))
    for row in rows:
        master = row["master"]
        text += ru.ADMIN_LIST_ROW.format(
            mark=readiness(master, row["week"]),
            name=master.name,
            slug=master.slug,
            week=row["week"],
            total=row["total"],
            plan=_plan_label(master, now),
        )

    send = message.edit_text if edit else message.answer
    await send(text, reply_markup=kb.admin_masters(rows))


def _plan_label(master, now: datetime) -> str:
    if not subscription.is_active(master, now):
        return ru.ADMIN_PLAN_EXPIRED
    days = subscription.days_left(master, now)
    word = ru.ADMIN_PLAN_TRIAL if subscription.is_trial(master) else ru.ADMIN_PLAN_PAID
    return f"{word} {days} дн."


# ---------------------------------------------------------------- карточка


@router.callback_query(F.data.startswith("am:"))
async def show_master(call: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(call):
        await call.answer()
        return

    now = datetime.now(UTC)
    card = await repo.admin_master_card(session, int(call.data.split(":")[1]), now)
    if card is None:
        await call.answer(ru.ADMIN_NOT_FOUND, show_alert=True)
        return

    await call.message.edit_text(
        _render_card(card, now), reply_markup=kb.admin_master_card(card["master"].id)
    )
    await call.answer()


@router.message(Command("master"))
async def cmd_master(message: Message, session: AsyncSession) -> None:
    """/master <slug> — карточка по адресу ссылки."""
    if not _is_admin(message):
        return

    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer(ru.ADMIN_MASTER_USAGE)
        return

    master = await repo.master_by_slug(session, parts[1])
    if master is None:
        await message.answer(ru.ADMIN_NOT_FOUND)
        return

    now = datetime.now(UTC)
    card = await repo.admin_master_card(session, master.id, now)
    await message.answer(
        _render_card(card, now), reply_markup=kb.admin_master_card(master.id)
    )


def _render_card(card: dict, now: datetime) -> str:
    master = card["master"]
    tz = ZoneInfo(master.tz)

    photos = card["photos"]
    photo_line = ", ".join(
        f"{ru.PHOTO_KIND_NAMES.get(kind, kind)} {count}" for kind, count in photos.items()
    ) or ru.PROFILE_EMPTY

    days = card["work_days"]
    days_line = (
        ", ".join(fmt.WEEKDAYS_SHORT[d] for d in days) if days else ru.PROFILE_EMPTY
    )

    reviews = (
        f"{card['reviews_avg']:.1f} ({card['reviews_count']})"
        if card["reviews_count"]
        else ru.PROFILE_EMPTY
    )

    return ru.ADMIN_CARD.format(
        mark=readiness(master, card["bookings_week"]),
        name=master.name,
        slug=master.slug,
        city=master.city or ru.PROFILE_EMPTY,
        tz=master.tz,
        niche=master.niche or ru.PROFILE_EMPTY,
        address=master.address or ru.PROFILE_EMPTY,
        phone=master.phone or ru.PROFILE_EMPTY,
        about=_short(master.about) or ru.PROFILE_EMPTY,
        services_active=card["services_active"],
        services_total=len(card["services"]),
        prices=_prices(card["services"]),
        days=days_line,
        photos=photo_line,
        clients=card["clients"],
        bookings_total=card["bookings_total"],
        bookings_week=card["bookings_week"],
        closures=card["closures"],
        revenue=fmt.money(card["revenue"]),
        reviews=reviews,
        last_booking=_ago(card["last_booking"], now),
        last_closure=_ago(card["last_closure"], now),
        registered=fmt.day_full(master.created_at.astimezone(tz).date()),
        plan=_plan_label(master, now),
        link=master_link(settings.bot_username, master.slug),
    )


def _prices(services) -> str:
    if not services:
        return ru.PROFILE_EMPTY
    shown = [
        f"{s.title} {fmt.money(s.price)}" + ("" if s.is_active else " (скрыта)")
        for s in services[:6]
    ]
    tail = f" и ещё {len(services) - 6}" if len(services) > 6 else ""
    return "; ".join(shown) + tail


def _short(text: str | None, limit: int = 90) -> str:
    if not text:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _ago(moment: datetime | None, now: datetime) -> str:
    if moment is None:
        return ru.ADMIN_NEVER
    return fmt.days_ago(moment, now)


# ---------------------------------------------------------------- подписка


@router.message(Command("grant"))
async def cmd_grant(message: Message, session: AsyncSession) -> None:
    """/grant <slug> <дней|месяц|год|навсегда> — продлить после оплаты."""
    if not _is_admin(message):
        return

    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer(ru.ADMIN_USAGE)
        return

    master = await repo.master_by_slug(session, parts[1])
    if master is None:
        await message.answer(ru.ADMIN_NOT_FOUND)
        return

    days = PERIODS.get(parts[2].lower())
    if days is None and parts[2].isdigit():
        days = int(parts[2])
    if days is None and parts[2].lower() not in FOREVER_WORDS:
        await message.answer(ru.ADMIN_USAGE)
        return

    tz = ZoneInfo(master.tz)
    if days is None:
        await subscription.grant_lifetime(session, master)
        until = ru.ADMIN_FOREVER
    else:
        await subscription.extend(session, master, days)
        until = fmt.day_full(master.plan_until.astimezone(tz).date())

    await message.answer(
        ru.ADMIN_GRANTED.format(name=master.name, slug=master.slug, until=until)
    )
    try:
        await message.bot.send_message(
            master.tg_user_id, ru.SUB_EXTENDED.format(until=until)
        )
    except Exception as exc:  # noqa: BLE001 — мастер мог заблокировать бота
        log.warning("master_notify_failed", master_id=master.id, error=str(exc))

    log.info("subscription_granted", master_id=master.id, period=parts[2])


# ---------------------------------------------------------------- удаление


@router.message(Command("delmaster"))
async def cmd_delete_master(message: Message, session: AsyncSession) -> None:
    """/delmaster <slug> — удалить мастера. Спрашивает подтверждение."""
    if not _is_admin(message):
        return

    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer(ru.ADMIN_DELETE_USAGE)
        return

    master = await repo.master_by_slug(session, parts[1])
    if master is None:
        await message.answer(ru.ADMIN_NOT_FOUND)
        return

    now = datetime.now(UTC)
    card = await repo.admin_master_card(session, master.id, now)

    # Показываем, что именно исчезнет: удаление необратимо.
    await message.answer(
        ru.ADMIN_DELETE_ASK.format(
            name=master.name,
            slug=master.slug,
            clients=card["clients"],
            bookings=card["bookings_total"],
            revenue=fmt.money(card["revenue"]),
        ),
        reply_markup=kb.admin_delete_confirm(master.id),
    )


@router.callback_query(F.data.startswith("amdel:"))
async def confirm_delete_master(call: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(call):
        await call.answer()
        return

    master_id = int(call.data.split(":")[1])
    master = await session.get(Master, master_id)
    if master is None:
        await call.answer(ru.ADMIN_NOT_FOUND, show_alert=True)
        return

    name, slug = master.name, master.slug
    await session.delete(master)
    await session.flush()

    await call.message.edit_text(ru.ADMIN_DELETED.format(name=name, slug=slug))
    await call.answer()
    log.info("master_deleted", master_id=master_id, slug=slug)
