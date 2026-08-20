"""Подписка мастера: пробный период и продление.

После окончания оплаты запись клиентов продолжает работать — отключать её
значит бить по клиентам мастера, а они ни при чём. Выключается ровно то,
за что платят: напоминания, лист ожидания и реактивация. Мастер видит, что
именно перестало работать, и это единственный честный повод продлить.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Master

WARN_DAYS = 3
#: «Навсегда» — это дата, до которой никто не доживёт в этом бизнесе.
#: Отдельное поле заводить не стали: одна дата проще двух состояний.
LIFETIME_UNTIL = datetime(2099, 1, 1, tzinfo=UTC)
LIFETIME_FROM_YEAR = 2090


def is_active(master: Master, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    return master.plan_until is not None and master.plan_until > now


def days_left(master: Master, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    if master.plan_until is None:
        return 0
    return max(0, (master.plan_until - now).days)


def is_trial(master: Master) -> bool:
    """Пробный период. Флаг явный: угадывать по дате создания хрупко."""
    return bool(master.is_trial)


def is_lifetime(master: Master) -> bool:
    return master.plan_until is not None and master.plan_until.year >= LIFETIME_FROM_YEAR


async def start_trial(
    session: AsyncSession, master: Master, now: datetime | None = None
) -> Master:
    now = now or datetime.now(UTC)
    master.plan_until = now + timedelta(days=settings.trial_days)
    master.is_trial = True
    await session.flush()
    return master


async def extend(
    session: AsyncSession, master: Master, days: int, now: datetime | None = None
) -> Master:
    """Продление считается от большей из дат: конца оплаты или сегодня.

    Иначе оплата за неделю до окончания сгорала бы вместе с остатком.
    """
    now = now or datetime.now(UTC)
    base = master.plan_until if master.plan_until and master.plan_until > now else now
    master.plan_until = base + timedelta(days=days)
    master.is_trial = False
    await session.flush()
    return master


async def grant_lifetime(session: AsyncSession, master: Master) -> Master:
    """Оплата навсегда. Дальше подписка не спрашивается никогда."""
    master.plan_until = LIFETIME_UNTIL
    master.is_trial = False
    await session.flush()
    return master
