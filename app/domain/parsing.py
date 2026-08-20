"""Разбор того, что мастер печатает руками.

Мастер пишет как удобно ей, а не как удобно программе: «10-20», «10:00 - 20:00»,
«с 11 до 18», «выходной». Всё это должно пониматься с первого раза — переспрос
на третьем поле означает, что настройку она не закончит.
"""

import re
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation

DAY_OFF_WORDS = {"выходной", "выходная", "выходные", "нет", "-", "—", "не работаю"}

_TIME = re.compile(r"(\d{1,2})(?:[:.](\d{2}))?")
_RANGE_SEP = re.compile(r"\s*(?:-|—|–|до)\s*")
#: Внутри даты разделяет только точка или слэш. Дефис отдан диапазону:
#: иначе «20.08-25.08» читается как 25-й год.
_DATE = re.compile(r"(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?")


def parse_hours(text: str) -> list[tuple[time, time]] | None:
    """«10-20» или «10:00-14:00, 16:00-20:00» → интервалы. Пустой список — выходной.

    None означает, что разобрать не удалось.
    """
    cleaned = text.strip().lower().replace("с ", "")
    if cleaned in DAY_OFF_WORDS:
        return []

    intervals: list[tuple[time, time]] = []
    for chunk in re.split(r"[,;]| и ", cleaned):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = _RANGE_SEP.split(chunk)
        if len(parts) != 2:
            return None
        start, end = _to_time(parts[0]), _to_time(parts[1])
        if start is None or end is None or end <= start:
            return None
        intervals.append((start, end))

    if not intervals:
        return None
    intervals.sort()
    for earlier, later in zip(intervals, intervals[1:], strict=False):
        if later[0] < earlier[1]:
            return None  # интервалы пересекаются
    return intervals


def _to_time(raw: str) -> time | None:
    match = _TIME.fullmatch(raw.strip())
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def parse_date_range(text: str, today: date) -> tuple[date, date] | None:
    """«18.08» или «18.08-25.08» → диапазон дат. Год подставляется сам."""
    cleaned = text.strip().lower()
    if cleaned in {"сегодня", "today"}:
        return today, today
    if cleaned in {"завтра", "tomorrow"}:
        return today + timedelta(days=1), today + timedelta(days=1)

    found = _DATE.findall(cleaned)
    if not found:
        return None

    dates = [d for d in (_to_date(item, today) for item in found) if d is not None]
    if not dates:
        return None
    if len(dates) == 1:
        return dates[0], dates[0]
    start, end = dates[0], dates[1]
    return (start, end) if end >= start else (end, start)


def _to_date(parts: tuple[str, str, str], today: date) -> date | None:
    day, month, year = parts
    try:
        day_i, month_i = int(day), int(month)
        if year:
            year_i = int(year)
            if year_i < 100:
                year_i += 2000
        else:
            year_i = today.year
        result = date(year_i, month_i, day_i)
    except ValueError:
        return None
    # Дата без года и уже прошедшая — значит, речь про следующий год.
    if not year and result < today:
        try:
            result = result.replace(year=year_i + 1)
        except ValueError:
            return None
    return result


def parse_money(text: str) -> Decimal | None:
    cleaned = re.sub(r"[^\d,.]", "", text.strip()).replace(",", ".")
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if 0 <= value < 10_000_000 else None


def parse_minutes(text: str) -> int | None:
    """«90», «1:30», «1 ч 30» → минуты."""
    cleaned = text.strip().lower()
    hours_match = re.search(r"(\d+)\s*(?:ч|час)", cleaned)
    minutes_match = re.search(r"(\d+)\s*(?:м|мин)", cleaned)
    if hours_match or minutes_match:
        total = int(hours_match.group(1)) * 60 if hours_match else 0
        total += int(minutes_match.group(1)) if minutes_match else 0
        return total if 0 < total <= 720 else None

    colon = re.fullmatch(r"(\d{1,2})[:.](\d{2})", cleaned)
    if colon:
        total = int(colon.group(1)) * 60 + int(colon.group(2))
        return total if 0 < total <= 720 else None

    digits = re.fullmatch(r"\d{1,3}", cleaned)
    if digits:
        total = int(digits.group())
        return total if 0 < total <= 720 else None
    return None


#: Сетка, которую мастер видит кнопками. Раньше семи и позже одиннадцати
#: вечера почти никто не работает, а лишние кнопки только мешают.
GRID_FIRST_HOUR = 7
GRID_LAST_HOUR = 22


def hours_to_intervals(hours: set[int]) -> list[tuple[time, time]]:
    """Отмеченные часы → рабочие интервалы.

    Подряд идущие часы склеиваются: {10,11,12,14,15} даёт 10:00–13:00 и
    14:00–16:00. Мастер отмечает «когда работаю», а не «когда перерыв».
    """
    if not hours:
        return []

    intervals: list[tuple[time, time]] = []
    ordered = sorted(hours)
    start = previous = ordered[0]

    for hour in ordered[1:]:
        if hour == previous + 1:
            previous = hour
            continue
        intervals.append((time(start), _end_of(previous)))
        start = previous = hour

    intervals.append((time(start), _end_of(previous)))
    return intervals


def _end_of(hour: int) -> time:
    """Час 22 заканчивается в 23:00; полночь как 24:00 записать нельзя."""
    return time(23, 59) if hour >= 23 else time(hour + 1)


def intervals_to_hours(intervals: list[tuple[time, time]]) -> set[int]:
    """Обратный разбор — чтобы показать текущее расписание отмеченным."""
    hours: set[int] = set()
    for start, end in intervals:
        last = end.hour if end.minute == 0 else end.hour + 1
        hours.update(range(start.hour, max(last, start.hour + 1)))
    return hours


def parse_past_range(text: str, today: date) -> tuple[date, date] | None:
    """То же, что parse_date_range, но для отчётов — то есть назад во времени.

    Разница в году. Для отпуска «18.08», уже прошедшее, означает следующий
    год: отдыхать собираются впереди. Для отчёта — наоборот, прошлый: считают
    то, что было. Один и тот же разбор дал бы пустой отчёт за будущую дату.
    """
    cleaned = text.strip().lower()
    if cleaned in {"сегодня", "today"}:
        return today, today
    if cleaned in {"вчера", "yesterday"}:
        return today - timedelta(days=1), today - timedelta(days=1)

    found = _DATE.findall(cleaned)
    dates = [d for d in (_to_past_date(item, today) for item in found) if d is not None]
    if not dates:
        return None
    if len(dates) == 1:
        return dates[0], dates[0]
    start, end = dates[0], dates[1]
    return (start, end) if end >= start else (end, start)


def _to_past_date(parts: tuple[str, str, str], today: date) -> date | None:
    day, month, year = parts
    try:
        day_i, month_i = int(day), int(month)
        if year:
            year_i = int(year)
            if year_i < 100:
                year_i += 2000
        else:
            year_i = today.year
        result = date(year_i, month_i, day_i)
    except ValueError:
        return None
    # Дата без года, которой ещё не было — значит, речь про прошлый год.
    if not year and result > today:
        try:
            result = result.replace(year=year_i - 1)
        except ValueError:
            return None
    return result
