"""Расчёт свободных окон. Чистая логика: ни базы, ни Telegram.

Главная операция — разность интервалов. Рабочие часы минус занятое время
даёт свободные куски, в которые дальше укладывается услуга целиком.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

GRID_STEP_MIN = 15
#: Нельзя записаться впритык: мастеру нужно время доехать и подготовиться.
MIN_LEAD_MIN = 120
HORIZON_DAYS = 30


@dataclass(frozen=True, slots=True, order=True)
class Interval:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Интервал должен быть с часовым поясом")
        if self.end <= self.start:
            raise ValueError(f"Пустой интервал: {self.start} — {self.end}")

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)

    def overlaps(self, other: "Interval") -> bool:
        return self.start < other.end and other.start < self.end


def merge(intervals: Sequence[Interval]) -> list[Interval]:
    """Склеивает пересекающиеся и соприкасающиеся интервалы."""
    out: list[Interval] = []
    for iv in sorted(intervals):
        if out and iv.start <= out[-1].end:
            if iv.end > out[-1].end:
                out[-1] = Interval(out[-1].start, iv.end)
        else:
            out.append(iv)
    return out


def subtract(base: Sequence[Interval], holes: Sequence[Interval]) -> list[Interval]:
    """Вычитает занятое время из рабочего.

    Единственное нетривиальное место во всём расчёте окон, поэтому вынесено
    отдельно и покрыто тестами на все виды перекрытий.
    """
    holes = merge(holes)
    result: list[Interval] = []

    for window in base:
        pieces = [window]
        for hole in holes:
            nxt: list[Interval] = []
            for piece in pieces:
                if not piece.overlaps(hole):
                    nxt.append(piece)
                    continue
                if hole.start > piece.start:
                    nxt.append(Interval(piece.start, hole.start))
                if hole.end < piece.end:
                    nxt.append(Interval(hole.end, piece.end))
            pieces = nxt
            if not pieces:
                break
        result.extend(pieces)

    return result


def day_windows(
    day: date, tz: ZoneInfo, hours: Sequence[tuple[time, time]]
) -> list[Interval]:
    """Рабочие часы конкретной даты, переведённые в UTC.

    Часовой пояс мастера применяется здесь и только здесь: дальше всё в UTC.
    """
    out: list[Interval] = []
    for start_t, end_t in hours:
        if end_t <= start_t:
            continue
        start = datetime.combine(day, start_t, tzinfo=tz).astimezone(UTC)
        end = datetime.combine(day, end_t, tzinfo=tz).astimezone(UTC)
        out.append(Interval(start, end))
    return merge(out)


def _ceil_to_grid(moment: datetime, step_min: int, tz: ZoneInfo) -> datetime:
    """Округляет вверх до ближайшей отметки сетки в поясе мастера.

    Округлять в UTC нельзя: пояса со смещением в 30 или 45 минут дадут
    окна вида 10:07, и мастер решит, что бот сломался.
    """
    local = moment.astimezone(tz)
    hour_start = local.replace(minute=0, second=0, microsecond=0)
    elapsed_min = (local - hour_start).total_seconds() / 60
    steps = math.ceil(elapsed_min / step_min)
    return (hour_start + timedelta(minutes=steps * step_min)).astimezone(UTC)


@dataclass(frozen=True, slots=True)
class SlotRequest:
    tz: ZoneInfo
    date_from: date
    date_to: date
    #: Длительность услуги без буфера — столько клиент проводит у мастера.
    duration_min: int
    #: Уборка после клиента. Занимает расписание, но клиенту не показывается.
    buffer_min: int
    #: День недели (0 — понедельник) → интервалы рабочего времени.
    working_hours: Mapping[int, Sequence[tuple[time, time]]]
    #: Записи и выходные, уже в UTC.
    busy: Sequence[Interval] = field(default_factory=tuple)
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    grid_step_min: int = GRID_STEP_MIN
    min_lead_min: int = MIN_LEAD_MIN
    horizon_days: int = HORIZON_DAYS

    @property
    def needed_min(self) -> int:
        return self.duration_min + self.buffer_min


def free_slots(req: SlotRequest) -> list[datetime]:
    """Начала свободных окон в UTC, по возрастанию.

    Окно годится, только если услуга вместе с буфером умещается в него целиком.
    """
    if req.needed_min <= 0:
        return []

    earliest = req.now + timedelta(minutes=req.min_lead_min)
    horizon = (req.now.astimezone(req.tz).date()) + timedelta(days=req.horizon_days)

    day = max(req.date_from, req.now.astimezone(req.tz).date())
    last_day = min(req.date_to, horizon)

    needed = timedelta(minutes=req.needed_min)
    step = timedelta(minutes=req.grid_step_min)
    slots: list[datetime] = []

    while day <= last_day:
        windows = day_windows(day, req.tz, req.working_hours.get(day.weekday(), ()))
        if windows:
            for piece in subtract(windows, req.busy):
                cursor = _ceil_to_grid(piece.start, req.grid_step_min, req.tz)
                while cursor + needed <= piece.end:
                    if cursor >= earliest:
                        slots.append(cursor)
                    cursor += step
        day += timedelta(days=1)

    return sorted(slots)


def group_by_day(slots: Sequence[datetime], tz: ZoneInfo) -> dict[date, list[datetime]]:
    """Раскладывает окна по датам в поясе мастера — так их показывают клиенту."""
    grouped: dict[date, list[datetime]] = {}
    for slot in slots:
        grouped.setdefault(slot.astimezone(tz).date(), []).append(slot)
    return grouped

#: Из чего мастер выбирает время при подтверждении. Полчаса — шаг, который
#: она держит в голове: «маникюр полтора, наращивание три».
DURATION_LADDER = (30, 60, 90, 120, 150, 180, 210, 240)
#: Уборка, дезинфекция, проветрить. Ноль — тоже осмысленный ответ.
BUFFER_LADDER = (0, 15, 30, 45)


def fitting(ladder: tuple[int, ...], current: int, room: int) -> list[int]:
    """Варианты из лесенки, которые влезают до следующей записи.

    Текущее значение остаётся всегда, даже если не влезает: услуга могла
    удлиниться после того, как запись уже легла в расписание, и убирать
    у мастера из виду её собственное число нельзя.
    """
    options = {value for value in ladder if value <= room}
    options.add(current)
    return sorted(options)
