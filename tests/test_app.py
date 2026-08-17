from fastapi.testclient import TestClient

from app.config import settings
from app.db.models import Base
from app.main import app


def test_healthz_answers_even_without_database():
    """Проверка здоровья обязана отвечать всегда, иначе она бесполезна."""
    with TestClient(app) as client:
        response = client.get("/healthz")

    assert response.status_code in (200, 503)
    body = response.json()
    assert set(body) == {"status", "version", "db", "bot"}


def test_webhook_rejects_wrong_secret(monkeypatch):
    monkeypatch.setattr(settings, "webhook_secret", "s3cret")
    with TestClient(app) as client:
        response = client.post(
            settings.webhook_path,
            json={"update_id": 1},
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        )
    assert response.status_code == 403


def test_webhook_rejects_missing_secret(monkeypatch):
    monkeypatch.setattr(settings, "webhook_secret", "s3cret")
    with TestClient(app) as client:
        response = client.post(settings.webhook_path, json={"update_id": 1})
    assert response.status_code == 403


def test_schema_has_the_constraint_that_prevents_double_booking():
    """Защита от двойной брони живёт в базе, а не в коде. Не должна пропасть."""
    bookings = Base.metadata.tables["bookings"]
    names = {c.name for c in bookings.constraints}
    assert "bookings_no_overlap" in names


#: Каждая денежная колонка схемы. Любой float здесь — дефект, блокирующий приёмку.
MONEY_COLUMNS = {
    ("services", "price"),
    ("bookings", "price_amount"),
    ("bookings", "discount_amount"),
    ("bookings", "points_amount"),
    ("bookings", "total_due"),
    ("payments", "amount"),
    ("sales_plans", "revenue_target"),
    ("day_closures", "revenue_total"),
    ("day_closures", "cash_expected"),
    ("day_closures", "cash_counted"),
    ("day_closures", "cash_diff"),
    ("expenses", "amount"),
    ("master_clients", "lifetime_revenue"),
    ("rewards", "cost_to_master"),
}


def test_no_float_anywhere_in_the_schema():
    from sqlalchemy import Float

    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            assert not isinstance(column.type, Float), (
                f"{table.name}.{column.name} — float в схеме"
            )


def test_money_columns_are_numeric_10_2():
    from sqlalchemy import Numeric

    for table_name, column_name in MONEY_COLUMNS:
        column = Base.metadata.tables[table_name].columns[column_name]
        assert isinstance(column.type, Numeric), f"{table_name}.{column_name} не Numeric"
        assert (column.type.precision, column.type.scale) == (10, 2), (
            f"{table_name}.{column_name} — не Numeric(10, 2)"
        )
