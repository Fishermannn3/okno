"""Разбор дат для отчётов смотрит назад, а не вперёд.

Та же строка «18.08» означает разное в разных местах: для отпуска — ближайшее
будущее, для отчёта — недавнее прошлое. Один разбор на двоих давал бы пустой
отчёт за дату, которой ещё не было.
"""

from datetime import date

from app.domain.parsing import parse_date_range, parse_past_range

TODAY = date(2026, 8, 20)


def test_past_date_without_year_stays_in_this_year():
    assert parse_past_range("18.08", TODAY) == (date(2026, 8, 18), date(2026, 8, 18))


def test_future_looking_date_falls_back_to_last_year():
    """«25.12» в августе — это прошлый декабрь, отчётов из будущего не бывает."""
    assert parse_past_range("25.12", TODAY) == (date(2025, 12, 25), date(2025, 12, 25))


def test_the_same_string_means_the_opposite_for_time_off():
    """Проверка, что две функции действительно расходятся, а не дублируются."""
    report = parse_past_range("25.12", TODAY)
    vacation = parse_date_range("25.12", TODAY)
    assert report[0].year == 2025
    assert vacation[0].year == 2026


def test_range_is_parsed_and_ordered():
    assert parse_past_range("1.08-15.08", TODAY) == (
        date(2026, 8, 1),
        date(2026, 8, 15),
    )


def test_reversed_range_is_straightened():
    assert parse_past_range("15.08 - 1.08", TODAY) == (
        date(2026, 8, 1),
        date(2026, 8, 15),
    )


def test_yesterday_is_understood():
    assert parse_past_range("вчера", TODAY) == (date(2026, 8, 19), date(2026, 8, 19))


def test_explicit_year_is_respected():
    assert parse_past_range("18.08.2024", TODAY)[0] == date(2024, 8, 18)


def test_nonsense_is_refused():
    assert parse_past_range("когда-нибудь", TODAY) is None
    assert parse_past_range("32.13", TODAY) is None
