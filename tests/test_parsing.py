"""Мастер печатает как ей удобно. Разбор обязан понимать с первого раза."""

from datetime import date, time
from decimal import Decimal

import pytest

from app.domain.parsing import parse_date_range, parse_hours, parse_minutes, parse_money

TODAY = date(2026, 8, 18)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10-20", [(time(10), time(20))]),
        ("10:00-20:00", [(time(10), time(20))]),
        ("10:00 - 20:00", [(time(10), time(20))]),
        ("с 11 до 18", [(time(11), time(18))]),
        ("9:30-18:45", [(time(9, 30), time(18, 45))]),
        ("10-14, 16-20", [(time(10), time(14)), (time(16), time(20))]),
        ("10:00-14:00 и 16:00-20:00", [(time(10), time(14)), (time(16), time(20))]),
    ],
)
def test_hours_understood(raw, expected):
    assert parse_hours(raw) == expected


@pytest.mark.parametrize("raw", ["выходной", "нет", "-", "Выходной"])
def test_day_off_is_an_empty_list_not_an_error(raw):
    assert parse_hours(raw) == []


@pytest.mark.parametrize(
    "raw",
    ["20-10", "25:00-30:00", "просто текст", "10", "10-14, 13-18"],
)
def test_broken_hours_return_none(raw):
    assert parse_hours(raw) is None


def test_overlapping_intervals_are_rejected():
    assert parse_hours("10-15, 14-20") is None


def test_single_date():
    assert parse_date_range("20.08", TODAY) == (date(2026, 8, 20), date(2026, 8, 20))


def test_date_range():
    assert parse_date_range("20.08-25.08", TODAY) == (date(2026, 8, 20), date(2026, 8, 25))


def test_past_date_without_year_means_next_year():
    """«10.01» в августе — это январь следующего года, а не прошедший."""
    assert parse_date_range("10.01", TODAY)[0] == date(2027, 1, 10)


def test_today_and_tomorrow_words():
    assert parse_date_range("сегодня", TODAY) == (TODAY, TODAY)
    assert parse_date_range("завтра", TODAY)[0] == date(2026, 8, 19)


def test_reversed_range_is_normalised():
    assert parse_date_range("25.08-20.08", TODAY) == (date(2026, 8, 20), date(2026, 8, 25))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2200", 2200), ("2 200", 2200), ("2200 ₽", 2200), ("1500,50", Decimal("1500.50"))],
)
def test_money(raw, expected):
    assert parse_money(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "abc", "99999999"])
def test_broken_money(raw):
    assert parse_money(raw) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("90", 90), ("1:30", 90), ("1 ч 30 мин", 90), ("2ч", 120), ("45 мин", 45)],
)
def test_minutes(raw, expected):
    assert parse_minutes(raw) == expected


@pytest.mark.parametrize("raw", ["0", "999", "текст"])
def test_broken_minutes(raw):
    assert parse_minutes(raw) is None


def test_dash_belongs_to_the_range_not_to_the_date():
    """«20.08-25.08» — диапазон, а не 25-й год."""
    start, end = parse_date_range("20.08-25.08", TODAY)
    assert (start.year, end.year) == (2026, 2026)
    assert (start.day, end.day) == (20, 25)
