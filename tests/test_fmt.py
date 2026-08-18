from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.domain import fmt

MSK = ZoneInfo("Europe/Moscow")
TODAY = date(2026, 8, 18)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1500, "1 500 ₽"), (2200, "2 200 ₽"), (900, "900 ₽"), (110000, "110 000 ₽"), (0, "0 ₽")],
)
def test_money_groups_thousands(value, expected):
    assert fmt.money(Decimal(value)).replace(fmt.NBSP, " ") == expected


def test_money_keeps_kopecks_only_when_they_exist():
    assert fmt.money(Decimal("1500.50")).replace(fmt.NBSP, " ") == "1 500.50 ₽"


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [(60, "1 ч"), (90, "1 ч 30 мин"), (45, "45 мин"), (150, "2 ч 30 мин")],
)
def test_duration(minutes, expected):
    assert fmt.duration(minutes) == expected


def test_day_label_always_carries_the_date():
    """«Завтра» без числа заставляет считать в уме."""
    assert fmt.day_label(TODAY, TODAY) == "Сегодня, 18 августа"
    assert fmt.day_label(date(2026, 8, 19), TODAY) == "Завтра, 19 августа"
    assert fmt.day_label(date(2026, 8, 21), TODAY) == "пт, 21 августа"


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (1, "1 окно"), (2, "2 окна"), (5, "5 окон"),
        (11, "11 окон"), (21, "21 окно"), (22, "22 окна"),
    ],
)
def test_slots_word_declines_correctly(n, expected):
    assert fmt.slots_word(n) == expected


def test_when_shows_master_local_time():
    moment = datetime(2026, 8, 18, 12, 0, tzinfo=UTC)  # 15:00 МСК
    assert fmt.when(moment, MSK, TODAY) == "Сегодня, 18 августа, 15:00"


def test_epoch_minutes_round_trip():
    moment = datetime(2026, 8, 18, 12, 0, tzinfo=UTC)
    assert fmt.from_epoch_minutes(fmt.epoch_minutes(moment)) == moment


def test_epoch_day_round_trip():
    assert fmt.from_epoch_day(fmt.epoch_day(TODAY)) == TODAY
