"""Цена одного оборота фонового цикла.

Планировщик заходит каждые полминуты и видит одни и те же записи: у всех
напоминания давно стоят. Если он каждый раз пытается вставить их заново,
холостой оборот стоит сотню обращений к базе — и растёт вместе с числом
мастеров. Здесь закреплено, что повторный заход почти бесплатен.
"""

from datetime import UTC, date, datetime

from sqlalchemy import event

from app.db import repo
from app.db.enums import Actor
from app.services import booking as booking_service
from app.services import onboarding, subscription
from app.workers import planner

WORKDAY = date(2030, 3, 13)
NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)

#: С запасом: важен порядок величины, а не точное число.
IDLE_QUERY_BUDGET = 12


def at(hour: int, day: int = 13) -> datetime:
    return datetime(2030, 3, day, hour - 3, 0, tzinfo=UTC)


class Counter:
    def __init__(self, session):
        self.engine = session.bind.sync_engine
        self.n = 0

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._hit)
        return self

    def __exit__(self, *exc):
        event.remove(self.engine, "before_cursor_execute", self._hit)

    def _hit(self, *args):
        self.n += 1


async def make_day(session):
    master = await onboarding.create_master(
        session, tg_user_id=960_001, name="Анна Полная", city="Москва",
        niche_code="nails", now=NOW,
    )
    await subscription.extend(session, master, days=365, now=NOW)
    service = (await repo.active_services(session, master.id))[0]
    for i, hour in enumerate((10, 12, 14, 16, 18)):
        client = await repo.upsert_client(
            session, tg_user_id=960_100 + i, name=f"Клиент {i}"
        )
        await repo.upsert_link(session, master.id, client.id)
        await booking_service.create_booking(
            session, master=master, client=client, service=service,
            starts_at=at(hour), created_by=Actor.master, now=NOW,
        )
    return master


async def test_idle_tick_is_cheap(session):
    """Второй заход не должен стоить как первый."""
    await make_day(session)
    await planner.plan_reminders(session, NOW)

    with Counter(session) as counter:
        await planner.plan_reminders(session, NOW)

    assert counter.n <= IDLE_QUERY_BUDGET, (
        f"холостой заход стоит {counter.n} запросов — "
        "проверьте, что уже поставленные напоминания не вставляются заново"
    )


async def test_idle_tick_plans_nothing_new(session):
    await make_day(session)
    assert await planner.plan_reminders(session, NOW) > 0
    assert await planner.plan_reminders(session, NOW) == 0


async def test_new_booking_is_still_picked_up_after_an_idle_tick(session):
    """Экономия не должна делать планировщик слепым к новым записям."""
    master = await make_day(session)
    service = (await repo.active_services(session, master.id))[0]
    await planner.plan_reminders(session, NOW)

    late = await repo.upsert_client(session, tg_user_id=960_900, name="Поздняя")
    await repo.upsert_link(session, master.id, late.id)
    # На 13-е день забит вплотную: свободные промежутки короче услуги.
    await booking_service.create_booking(
        session, master=master, client=late, service=service,
        starts_at=at(11, day=14), created_by=Actor.master, now=NOW,
    )

    assert await planner.plan_reminders(session, NOW) == 2
