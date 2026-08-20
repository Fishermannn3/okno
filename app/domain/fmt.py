"""Форматирование для человека: даты, деньги, длительность.

Всё, что видит клиент, собирается здесь, чтобы «18 августа» и «2 200 ₽»
выглядели одинаково во всех экранах.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from html import escape
from zoneinfo import ZoneInfo

MONTHS_GENITIVE = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
WEEKDAYS_SHORT = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
WEEKDAYS_FULL = (
    "понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье",
)

NBSP = " "


def money(value: Decimal | int | float) -> str:
    """2200 → «2 200 ₽». Дробные копейки показываем, только если они есть."""
    amount = Decimal(value)
    whole = amount.quantize(Decimal("1")) if amount == amount.to_integral() else amount
    text = f"{whole:,.0f}" if amount == amount.to_integral() else f"{whole:,.2f}"
    return text.replace(",", NBSP) + NBSP + "₽"


def duration(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours} ч {mins} мин"
    if hours:
        return f"{hours} ч"
    return f"{mins} мин"


def day_label(day: date, today: date) -> str:
    """«Сегодня, 18 августа» или «чт, 21 августа».

    Дата стоит рядом со словом всегда: «завтра» без числа заставляет
    клиента считать в уме, а мастера — сверяться с календарём.
    """
    date_part = f"{day.day} {MONTHS_GENITIVE[day.month - 1]}"
    delta = (day - today).days
    if delta == 0:
        return f"Сегодня, {date_part}"
    if delta == 1:
        return f"Завтра, {date_part}"
    return f"{WEEKDAYS_SHORT[day.weekday()]}, {date_part}"


def day_full(day: date) -> str:
    return f"{day.day} {MONTHS_GENITIVE[day.month - 1]}"


def clock(moment: datetime, tz: ZoneInfo) -> str:
    return moment.astimezone(tz).strftime("%H:%M")


def when(moment: datetime, tz: ZoneInfo, today: date) -> str:
    """«Завтра, 15:00» или «чт, 18 августа, 15:00»."""
    local = moment.astimezone(tz)
    return f"{day_label(local.date(), today)}, {local.strftime('%H:%M')}"


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def slots_word(n: int) -> str:
    return f"{n} {plural(n, 'окно', 'окна', 'окон')}"


def days_ago(last: datetime, now: datetime) -> str:
    days = max(0, (now - last).days)
    if days == 0:
        return "сегодня"
    return f"{days} {plural(days, 'день', 'дня', 'дней')} назад"


def epoch_minutes(moment: datetime) -> int:
    """Компактная метка времени для callback_data — там всего 64 байта."""
    return int(moment.timestamp()) // 60


def from_epoch_minutes(value: int) -> datetime:
    return datetime.fromtimestamp(value * 60, tz=ZoneInfo("UTC"))


def epoch_day(day: date) -> int:
    return (day - date(1970, 1, 1)).days


def from_epoch_day(value: int) -> date:
    return date(1970, 1, 1) + timedelta(days=value)


def mention(name: str, tg_user_id: int | None, username: str | None) -> str:
    """Имя клиента ссылкой на его профиль в Telegram.

    Ник надёжнее числового упоминания: ссылка на @nickname работает всюду,
    а tg://user?id= — только там, где собеседник уже известен приложению.
    Призрака, заведённого руками, оставляем текстом: открывать нечего.
    """
    safe = escape(name)
    if username:
        return f'<a href="https://t.me/{username}">{safe}</a>'
    if tg_user_id:
        return f'<a href="tg://user?id={tg_user_id}">{safe}</a>'
    return safe
