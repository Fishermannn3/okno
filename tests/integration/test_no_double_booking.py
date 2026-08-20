"""Проверка главного обещания схемы на живой базе.

Двойную бронь ловит ограничение bookings_no_overlap, а не код приложения.
Без работающего PostgreSQL тест пропускается — запускается в CI и там, где
поднят docker compose.
"""

import os
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.config import settings

#: Отдельная тестовая база, если задана; иначе рабочая из .env.
DSN = os.getenv("TEST_DATABASE_URL") or settings.database_url
TZ = UTC


@pytest.fixture(scope="module")
def engine():
    if not DSN:
        pytest.skip("DATABASE_URL не задан")
    eng = create_engine(DSN, future=True)
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        pytest.skip(f"база недоступна: {type(exc).__name__}")
    return eng


@pytest.fixture
def fixtures(engine):
    """Мастер, клиент и услуга. Всё чистится после теста."""
    marker = uuid.uuid4().hex[:8]
    with engine.begin() as conn:
        master_id = conn.execute(
            text(
                "INSERT INTO masters (tg_user_id, slug, name, tz, is_active) "
                "VALUES (:tg, :slug, 'Тест', 'Europe/Moscow', true) RETURNING id"
            ),
            {"tg": int(marker, 16) % 10**9, "slug": f"t{marker}"},
        ).scalar_one()
        client_id = conn.execute(
            text(
                "INSERT INTO clients (name, is_bot_blocked) "
                "VALUES ('Клиент', false) RETURNING id"
            )
        ).scalar_one()
        service_id = conn.execute(
            text(
                "INSERT INTO services "
                "(master_id, title, price, duration_min, buffer_min, is_active, sort_order) "
                "VALUES (:m, 'Маникюр', 1500, 60, 15, true, 0) RETURNING id"
            ),
            {"m": master_id},
        ).scalar_one()

    yield master_id, client_id, service_id

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM bookings WHERE master_id = :m"), {"m": master_id})
        conn.execute(text("DELETE FROM services WHERE master_id = :m"), {"m": master_id})
        conn.execute(text("DELETE FROM masters WHERE id = :m"), {"m": master_id})
        conn.execute(text("DELETE FROM clients WHERE id = :c"), {"c": client_id})


def _insert(conn, master_id, client_id, service_id, start_hour, end_hour, status="confirmed"):
    day = datetime(2030, 3, 14, tzinfo=TZ)
    return conn.execute(
        text(
            "INSERT INTO bookings "
            "(id, master_id, client_id, service_id, starts_at, ends_at, business_date, "
            " duration_min, buffer_min, "
            " status, source, price_amount, discount_amount, points_amount, created_by) "
            "VALUES (:id, :m, :c, :s, :start, :end, :bd, 60, 0, :status, 'direct', "
            "        :price, 0, 0, 'client') RETURNING id"
        ),
        {
            "id": uuid.uuid4(),
            "m": master_id,
            "c": client_id,
            "s": service_id,
            "start": day + timedelta(hours=start_hour),
            "end": day + timedelta(hours=end_hour),
            "bd": date(2030, 3, 14),
            "status": status,
            "price": Decimal("1500.00"),
        },
    ).scalar_one()


def test_overlapping_booking_is_rejected(engine, fixtures):
    master_id, client_id, service_id = fixtures
    with engine.begin() as conn:
        _insert(conn, master_id, client_id, service_id, 15, 16.5)

    with pytest.raises(IntegrityError), engine.begin() as conn:
        _insert(conn, master_id, client_id, service_id, 16, 17)


def test_adjacent_booking_is_allowed(engine, fixtures):
    """Границы касаются, но не пересекаются: tstzrange полуинтервальный."""
    master_id, client_id, service_id = fixtures
    with engine.begin() as conn:
        _insert(conn, master_id, client_id, service_id, 15, 16.5)
        _insert(conn, master_id, client_id, service_id, 16.5, 18)


def test_cancelled_booking_frees_the_slot(engine, fixtures):
    master_id, client_id, service_id = fixtures
    with engine.begin() as conn:
        _insert(conn, master_id, client_id, service_id, 15, 16.5, status="cancelled_by_client")
        _insert(conn, master_id, client_id, service_id, 15, 16.5)


def test_other_master_may_work_at_the_same_time(engine, fixtures):
    master_id, client_id, service_id = fixtures
    marker = uuid.uuid4().hex[:8]
    with engine.begin() as conn:
        _insert(conn, master_id, client_id, service_id, 15, 16.5)
        other_id = conn.execute(
            text(
                "INSERT INTO masters (tg_user_id, slug, name, tz, is_active) "
                "VALUES (:tg, :slug, 'Другая', 'Europe/Moscow', true) RETURNING id"
            ),
            {"tg": int(marker, 16) % 10**9, "slug": f"o{marker}"},
        ).scalar_one()
        other_service = conn.execute(
            text(
                "INSERT INTO services "
                "(master_id, title, price, duration_min, buffer_min, is_active, sort_order) "
                "VALUES (:m, 'Брови', 1200, 45, 10, true, 0) RETURNING id"
            ),
            {"m": other_id},
        ).scalar_one()
        _insert(conn, other_id, client_id, other_service, 15, 16.5)

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM bookings WHERE master_id = :m"), {"m": other_id})
        conn.execute(text("DELETE FROM services WHERE master_id = :m"), {"m": other_id})
        conn.execute(text("DELETE FROM masters WHERE id = :m"), {"m": other_id})
