"""Рабочий день считается в поясе мастера, а не в UTC.

Иначе вечерние записи уезжают в соседний день, и выручка за смену не сходится
именно там, где мастер уверена, что это ещё сегодня.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.services.booking import business_date_of


def test_moscow_evening_stays_in_the_same_day():
    moment = datetime(2026, 8, 18, 18, 30, tzinfo=UTC)  # 21:30 МСК
    assert business_date_of(moment, ZoneInfo("Europe/Moscow")) == date(2026, 8, 18)


def test_vladivostok_morning_belongs_to_the_local_day():
    """08:00 во Владивостоке — это ещё вчерашние сутки по UTC."""
    moment = datetime(2026, 8, 17, 22, 0, tzinfo=UTC)
    assert business_date_of(moment, ZoneInfo("Asia/Vladivostok")) == date(2026, 8, 18)
    assert moment.date() == date(2026, 8, 17)  # наивный расчёт дал бы не тот день


def test_far_east_offset_shifts_the_date_forward():
    moment = datetime(2026, 8, 17, 20, 0, tzinfo=UTC)
    assert business_date_of(moment, ZoneInfo("Pacific/Kiritimati")) == date(2026, 8, 18)


def test_kaliningrad_late_night_rolls_over_correctly():
    moment = datetime(2026, 8, 17, 23, 30, tzinfo=UTC)  # 01:30 по Калининграду
    assert business_date_of(moment, ZoneInfo("Europe/Kaliningrad")) == date(2026, 8, 18)
