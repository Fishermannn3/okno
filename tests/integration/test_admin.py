"""Панель владельца на живой базе.

Регистрация — не результат. Результат — мастер, который завёл адрес,
поправил прайс и к которому записываются. Карточка должна это показывать.
"""

from datetime import UTC, datetime

from app.bot.handlers.admin import COLD_MARK, PARTIAL_MARK, READY_MARK, readiness
from app.db import repo
from app.services import booking as booking_service
from app.services import onboarding

NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


async def make_master(session, tg: int = 960_001, name: str = "Анна"):
    return await onboarding.create_master(
        session, tg_user_id=tg, name=name, city="Москва", niche_code="nails", now=NOW
    )


async def test_card_of_a_fresh_master(session):
    master = await make_master(session)
    card = await repo.admin_master_card(session, master.id, NOW)

    assert card["master"].id == master.id
    assert card["services_active"] == 5
    assert card["work_days"] == [0, 1, 2, 3, 4, 5]
    assert card["clients"] == 0
    assert card["bookings_total"] == 0
    assert card["photos"] == {}
    assert card["last_booking"] is None


async def test_card_reflects_real_activity(session):
    master = await make_master(session)
    service = (await repo.active_services(session, master.id))[0]
    client = await repo.upsert_client(session, tg_user_id=960_500, name="Мария")
    await repo.upsert_link(session, master.id, client.id)

    await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=datetime(2030, 3, 13, 12, tzinfo=UTC), now=NOW,
    )
    await repo.add_photo(session, master_id=master.id, kind="work", tg_file_id="a")

    # created_at ставит база реальным временем, поэтому «за неделю» считаем
    # от него же — в бою эти две отметки всегда совпадают.
    card = await repo.admin_master_card(session, master.id, datetime.now(UTC))
    assert card["clients"] == 1
    assert card["bookings_total"] == 1
    assert card["bookings_week"] == 1
    assert card["photos"] == {"work": 1}
    assert card["last_booking"] is not None


async def test_missing_master_gives_nothing(session):
    assert await repo.admin_master_card(session, 10**9, NOW) is None


async def test_overview_lists_every_master(session):
    first = await make_master(session, 960_001, "Анна")
    second = await make_master(session, 960_002, "Ольга")

    rows = await repo.masters_overview(session, NOW)
    ids = {row["master"].id for row in rows}
    assert {first.id, second.id} <= ids
    assert all(row["week"] == 0 for row in rows if row["master"].id == first.id)


async def test_readiness_marks_tell_who_needs_attention(session):
    """Владелец должен с одного взгляда понимать, кому писать первым."""
    master = await make_master(session)

    assert readiness(master, week_bookings=0) == COLD_MARK

    master.address = "ул. Пушкина 10"
    assert readiness(master, week_bookings=0) == PARTIAL_MARK
    assert readiness(master, week_bookings=3) == READY_MARK

    master.address = None
    assert readiness(master, week_bookings=3) == PARTIAL_MARK
