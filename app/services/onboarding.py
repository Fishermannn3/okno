"""Создание мастера: профиль, прайс из пресета, часы работы.

Мастер не вводит прайс с нуля — выбирает нишу и правит цифры. Онбординг,
который просит заполнить двадцать полей, не проходит никто.
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repo
from app.db.models import LoyaltySettings, Master, Service, WorkingHours
from app.domain.presets import DEFAULT_WORKING_HOURS, NICHES, timezone_for_city
from app.domain.slugs import slugify, unique_slug
from app.services import subscription


async def create_master(
    session: AsyncSession,
    *,
    tg_user_id: int,
    name: str,
    city: str,
    niche_code: str,
    now: datetime | None = None,
) -> Master:
    niche = NICHES[niche_code]

    base = slugify(name)
    slug = unique_slug(base, await repo.taken_slugs(session, base))

    master = Master(
        tg_user_id=tg_user_id,
        slug=slug,
        name=name.strip(),
        city=city.strip(),
        tz=timezone_for_city(city),
        niche=niche.title,
        is_active=True,
    )
    session.add(master)
    await session.flush()

    for order, preset in enumerate(niche.services):
        session.add(
            Service(
                master_id=master.id,
                title=preset.title,
                price=preset.price,
                duration_min=preset.duration_min,
                buffer_min=preset.buffer_min,
                cycle_days=preset.cycle_days or None,
                is_active=True,
                sort_order=order,
            )
        )

    for weekday, intervals in DEFAULT_WORKING_HOURS.items():
        for start_time, end_time in intervals:
            session.add(
                WorkingHours(
                    master_id=master.id,
                    weekday=weekday,
                    start_time=start_time,
                    end_time=end_time,
                )
            )

    session.add(LoyaltySettings(master_id=master.id))

    # Пробный период открывается сразу: мастер без подписки не получает
    # ни напоминаний, ни листа ожидания, и бот выглядит сломанным.
    await subscription.start_trial(session, master, now)

    await session.flush()
    return master
