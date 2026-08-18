from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.domain.slots import (
    Interval,
    SlotRequest,
    day_windows,
    free_slots,
    group_by_day,
    merge,
    subtract,
)

MSK = ZoneInfo("Europe/Moscow")


def iv(start_hour: float, end_hour: float) -> Interval:
    base = datetime(2030, 3, 14, tzinfo=UTC)
    return Interval(base + timedelta(hours=start_hour), base + timedelta(hours=end_hour))


# ---------- разность интервалов ----------


def test_hole_in_the_middle_splits_the_window():
    assert subtract([iv(10, 18)], [iv(13, 14)]) == [iv(10, 13), iv(14, 18)]


def test_hole_covering_everything_leaves_nothing():
    assert subtract([iv(10, 18)], [iv(9, 19)]) == []


def test_hole_exactly_matching_leaves_nothing():
    assert subtract([iv(10, 18)], [iv(10, 18)]) == []


def test_hole_on_the_left_trims_the_start():
    assert subtract([iv(10, 18)], [iv(9, 12)]) == [iv(12, 18)]


def test_hole_on_the_right_trims_the_end():
    assert subtract([iv(10, 18)], [iv(16, 20)]) == [iv(10, 16)]


def test_touching_at_the_border_removes_nothing():
    assert subtract([iv(10, 18)], [iv(18, 20)]) == [iv(10, 18)]
    assert subtract([iv(10, 18)], [iv(8, 10)]) == [iv(10, 18)]


def test_no_holes_returns_the_window_untouched():
    assert subtract([iv(10, 18)], []) == [iv(10, 18)]


def test_several_holes_cut_several_pieces():
    assert subtract([iv(9, 21)], [iv(10, 11), iv(13, 14), iv(18, 19)]) == [
        iv(9, 10),
        iv(11, 13),
        iv(14, 18),
        iv(19, 21),
    ]


def test_overlapping_holes_are_merged_first():
    assert subtract([iv(9, 21)], [iv(10, 13), iv(12, 15)]) == [iv(9, 10), iv(15, 21)]


def test_two_windows_one_hole():
    assert subtract([iv(9, 13), iv(15, 20)], [iv(12, 16)]) == [iv(9, 12), iv(16, 20)]


def test_merge_joins_touching_intervals():
    assert merge([iv(10, 12), iv(12, 14)]) == [iv(10, 14)]


def test_empty_interval_is_rejected():
    with pytest.raises(ValueError, match="Пустой интервал"):
        iv(12, 12)


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError, match="часовым поясом"):
        Interval(datetime(2030, 3, 14, 10), datetime(2030, 3, 14, 12))


# ---------- рабочие часы и пояс ----------


def test_day_windows_convert_master_local_time_to_utc():
    windows = day_windows(date(2030, 3, 14), MSK, [(time(10, 0), time(20, 0))])
    assert windows[0].start == datetime(2030, 3, 14, 7, tzinfo=UTC)  # МСК = UTC+3
    assert windows[0].end == datetime(2030, 3, 14, 17, tzinfo=UTC)


def test_day_windows_support_a_lunch_break():
    windows = day_windows(
        date(2030, 3, 14), MSK, [(time(10, 0), time(14, 0)), (time(16, 0), time(20, 0))]
    )
    assert len(windows) == 2


# ---------- окна ----------


def request(**kwargs) -> SlotRequest:
    defaults = dict(
        tz=MSK,
        date_from=date(2030, 3, 14),
        date_to=date(2030, 3, 14),
        duration_min=60,
        buffer_min=15,
        working_hours={3: [(time(10, 0), time(14, 0))]},  # четверг
        busy=(),
        now=datetime(2030, 3, 13, 12, tzinfo=UTC),
    )
    return SlotRequest(**{**defaults, **kwargs})


def local_times(slots) -> list[str]:
    return [s.astimezone(MSK).strftime("%H:%M") for s in slots]


def test_slots_step_by_fifteen_minutes_and_fit_the_service_whole():
    """10:00–14:00, услуга 60 + буфер 15: последнее окно начинается в 12:45."""
    assert local_times(free_slots(request())) == [
        "10:00", "10:15", "10:30", "10:45",
        "11:00", "11:15", "11:30", "11:45",
        "12:00", "12:15", "12:30", "12:45",
    ]


def test_buffer_shortens_the_tail_of_the_day():
    without_buffer = local_times(free_slots(request(buffer_min=0)))
    assert without_buffer[-1] == "13:00"


def test_booking_blocks_the_slots_it_covers():
    """Занято 11:00-12:15 МСК. Свободный хвост дня открывается сразу после."""
    busy = [
        Interval(
            datetime(2030, 3, 14, 8, tzinfo=UTC),  # 11:00 МСК
            datetime(2030, 3, 14, 9, 15, tzinfo=UTC),  # 12:15 МСК, с буфером
        )
    ]
    assert local_times(free_slots(request(busy=busy))) == ["12:15", "12:30", "12:45"]


def test_gap_shorter_than_service_plus_buffer_is_not_offered():
    """Перед записью в 11:00 остаётся ровно час, а услуга с буфером просит 75 минут.

    Предложить 10:00 значило бы наложить уборку на следующую клиентку.
    """
    busy = [
        Interval(
            datetime(2030, 3, 14, 8, tzinfo=UTC),
            datetime(2030, 3, 14, 9, 15, tzinfo=UTC),
        )
    ]
    assert "10:00" not in local_times(free_slots(request(busy=busy)))
    # без буфера час свободен и окно появляется
    assert "10:00" in local_times(free_slots(request(busy=busy, buffer_min=0)))


def test_day_off_produces_no_slots():
    assert free_slots(request(working_hours={0: [(time(10, 0), time(20, 0))]})) == []


def test_minimum_lead_time_hides_the_nearest_slots():
    """Сейчас 10:30 МСК, плечо 2 часа — всё до 12:30 недоступно."""
    slots = free_slots(
        request(
            now=datetime(2030, 3, 14, 7, 30, tzinfo=UTC),
            working_hours={3: [(time(10, 0), time(18, 0))]},
        )
    )
    assert local_times(slots)[0] == "12:30"


def test_past_days_are_skipped():
    slots = free_slots(
        request(
            date_from=date(2030, 3, 10),
            date_to=date(2030, 3, 14),
            now=datetime(2030, 3, 14, 5, tzinfo=UTC),
        )
    )
    assert {s.astimezone(MSK).date() for s in slots} == {date(2030, 3, 14)}


def test_horizon_cuts_the_far_future():
    slots = free_slots(
        request(
            date_from=date(2030, 3, 14),
            date_to=date(2030, 12, 31),
            horizon_days=7,
        )
    )
    assert max(s.astimezone(MSK).date() for s in slots) <= date(2030, 3, 21)


def test_slots_land_on_the_grid_in_a_half_hour_timezone():
    """Индия — UTC+5:30. Окна должны быть ровными по местному времени."""
    tz = ZoneInfo("Asia/Kolkata")
    slots = free_slots(
        request(tz=tz, working_hours={3: [(time(10, 0), time(12, 0))]})
    )
    minutes = {s.astimezone(tz).minute for s in slots}
    assert minutes <= {0, 15, 30, 45}


def test_service_longer_than_the_working_day_yields_nothing():
    assert free_slots(request(duration_min=600)) == []


def test_group_by_day_uses_master_timezone():
    slots = free_slots(
        request(
            date_from=date(2030, 3, 14),
            date_to=date(2030, 3, 15),
            working_hours={3: [(time(10, 0), time(12, 0))], 4: [(time(10, 0), time(12, 0))]},
        )
    )
    grouped = group_by_day(slots, MSK)
    assert sorted(grouped) == [date(2030, 3, 14), date(2030, 3, 15)]
