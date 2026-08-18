"""Витрина мастера на живой базе.

Эти функции выкатились без тестов и сломали /start: dict() на результате
SQLAlchemy падает, потому что у Result есть .keys() и он принимается за
словарь. Теперь каждая покрыта.
"""

from datetime import UTC, datetime

from app.db import repo
from app.db.models import Review
from app.services import onboarding

NOW = datetime(2030, 3, 12, 9, 0, tzinfo=UTC)


async def make_master(session, tg: int = 950_001):
    return await onboarding.create_master(
        session, tg_user_id=tg, name="Анна", city="Москва", niche_code="nails", now=NOW
    )


async def test_photo_counts_on_empty_showcase(session):
    """Пустая витрина — самый частый случай: так выглядит любой новый мастер."""
    master = await make_master(session)
    assert await repo.photo_counts(session, master.id) == {}


async def test_photo_counts_after_adding(session):
    master = await make_master(session)
    await repo.add_photo(session, master_id=master.id, kind="work", tg_file_id="a")
    await repo.add_photo(session, master_id=master.id, kind="work", tg_file_id="b")
    await repo.add_photo(session, master_id=master.id, kind="place", tg_file_id="c")

    assert await repo.photo_counts(session, master.id) == {"work": 2, "place": 1}


async def test_photos_come_back_in_order(session):
    master = await make_master(session)
    for file_id in ("a", "b", "c"):
        await repo.add_photo(session, master_id=master.id, kind="work", tg_file_id=file_id)

    photos = await repo.photos_of(session, master.id, "work")
    assert [p.tg_file_id for p in photos] == ["a", "b", "c"]


async def test_limit_stops_further_photos(session):
    master = await make_master(session)
    limit = repo.PHOTO_LIMITS["directions"]

    for index in range(limit):
        assert await repo.add_photo(
            session, master_id=master.id, kind="directions", tg_file_id=f"f{index}"
        ) is not None

    assert await repo.add_photo(
        session, master_id=master.id, kind="directions", tg_file_id="over"
    ) is None


async def test_clearing_one_section_keeps_the_others(session):
    master = await make_master(session)
    await repo.add_photo(session, master_id=master.id, kind="work", tg_file_id="a")
    await repo.add_photo(session, master_id=master.id, kind="place", tg_file_id="b")

    removed = await repo.clear_photos(session, master.id, "work")
    assert removed == 1
    assert await repo.photo_counts(session, master.id) == {"place": 1}


async def test_photos_of_two_masters_do_not_mix(session):
    first = await make_master(session, 950_001)
    second = await make_master(session, 950_002)

    await repo.add_photo(session, master_id=first.id, kind="work", tg_file_id="a")

    assert len(await repo.photos_of(session, first.id, "work")) == 1
    assert await repo.photos_of(session, second.id, "work") == []


async def test_reviews_summary_when_there_are_none(session):
    master = await make_master(session)
    count, average, latest = await repo.reviews_summary(session, master.id)
    assert (count, average, latest) == (0, 0.0, [])


async def test_reviews_summary_averages_and_keeps_texts(session):
    from app.services import booking as booking_service

    master = await make_master(session)
    service = (await repo.active_services(session, master.id))[0]
    client = await repo.upsert_client(session, tg_user_id=950_500, name="Мария")

    booking = await booking_service.create_booking(
        session, master=master, client=client, service=service,
        starts_at=datetime(2030, 3, 13, 12, tzinfo=UTC), now=NOW,
    )
    session.add(
        Review(
            master_id=master.id,
            client_id=client.id,
            booking_id=booking.id,
            rating=5,
            text="Всё понравилось",
        )
    )
    await session.flush()

    count, average, latest = await repo.reviews_summary(session, master.id)
    assert count == 1
    assert average == 5.0
    assert latest[0].text == "Всё понравилось"


async def test_client_menu_builds_for_a_brand_new_master(session):
    """Именно здесь /start и падал: меню собирается при каждом входе клиента."""
    from app.bot.handlers.client import master_menu_for

    master = await make_master(session)
    markup = await master_menu_for(session, master)

    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert any("Записаться" in x for x in labels)
    # Пустых вкладок у нового мастера быть не должно.
    assert not any("Работы" in x for x in labels)
    assert not any("Отзывы" in x for x in labels)


async def test_client_menu_shows_tabs_once_there_is_content(session):
    from app.bot.handlers.client import master_menu_for

    master = await make_master(session)
    master.address = "ул. Пушкина 10"
    await repo.add_photo(session, master_id=master.id, kind="work", tg_file_id="a")
    await session.flush()

    markup = await master_menu_for(session, master)
    labels = [b.text for row in markup.inline_keyboard for b in row]

    assert any("Работы" in x for x in labels)
    assert any("Как добраться" in x for x in labels)
