"""Доступ к данным мастера.

Идентификаторы услуг и мастеров последовательные, поэтому их можно
перебрать. Без проверки посторонний вытащил бы чужой прайс и адрес — а у
мастера, работающего на дому, это адрес квартиры.
"""

from datetime import UTC, datetime

from app.bot.security import has_access
from app.db import repo
from app.services import onboarding

NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


async def make_master(session, tg: int, name: str = "Анна"):
    return await onboarding.create_master(
        session, tg_user_id=tg, name=name, city="Москва", niche_code="nails", now=NOW
    )


async def test_stranger_cannot_reach_master_data(session):
    master = await make_master(session, 940_001)
    await repo.upsert_client(session, tg_user_id=940_900, name="Посторонний")

    assert await has_access(session, 940_900, master.id) is False


async def test_unknown_telegram_user_has_no_access(session):
    master = await make_master(session, 940_001)
    assert await has_access(session, 940_999, master.id) is False


async def test_client_who_opened_the_link_gets_access(session):
    master = await make_master(session, 940_001)
    client = await repo.upsert_client(session, tg_user_id=940_500, name="Мария")
    await repo.upsert_link(session, master.id, client.id)

    assert await has_access(session, 940_500, master.id) is True


async def test_master_always_sees_her_own_data(session):
    master = await make_master(session, 940_001)
    assert await has_access(session, 940_001, master.id) is True


async def test_one_master_cannot_read_another(session):
    first = await make_master(session, 940_001, "Анна")
    second = await make_master(session, 940_002, "Ольга")

    assert await has_access(session, 940_002, first.id) is False
    assert await has_access(session, 940_001, second.id) is False


async def test_client_of_one_master_cannot_reach_another(session):
    """Клиентка Анны не должна видеть прайс и адрес Ольги перебором."""
    first = await make_master(session, 940_001, "Анна")
    second = await make_master(session, 940_002, "Ольга")

    client = await repo.upsert_client(session, tg_user_id=940_500, name="Мария")
    await repo.upsert_link(session, first.id, client.id)

    assert await has_access(session, 940_500, first.id) is True
    assert await has_access(session, 940_500, second.id) is False
