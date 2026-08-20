"""Клавиатуры и разбор callback_data.

В callback_data всего 64 байта, поэтому время едет числом — минутами от эпохи.
Идентификатор услуги несёт в себе и мастера, так что состояние диалога
клиенту не нужно вовсе: любая кнопка работает сама по себе, даже спустя сутки.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.db.models import Booking, Service
from app.domain import fmt, parsing
from app.texts import ru

TIMES_PER_ROW = 4
DAYS_SHOWN = 8


def parse(data: str) -> tuple[str, list[str]]:
    head, _, tail = data.partition(":")
    return head, tail.split(":") if tail else []


# ---------------------------------------------------------------- клиент


def master_menu(
    master_id: int,
    *,
    has_address: bool,
    has_works: bool = False,
    has_reviews: bool = False,
) -> InlineKeyboardMarkup:
    """Вкладки показываем, только если мастеру есть что в них показать.

    Пустая вкладка «Работы» выглядит хуже, чем её отсутствие.
    """
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text=ru.BTN_BOOK, callback_data=f"svcs:{master_id}"))
    kb.row(InlineKeyboardButton(text=ru.BTN_MY, callback_data=f"my:{master_id}"))

    extras = []
    if has_works:
        extras.append(
            InlineKeyboardButton(text=ru.BTN_WORKS, callback_data=f"works:{master_id}")
        )
    if has_reviews:
        extras.append(
            InlineKeyboardButton(text=ru.BTN_REVIEWS, callback_data=f"revs:{master_id}")
        )
    if extras:
        kb.row(*extras)

    if has_address:
        kb.row(
            InlineKeyboardButton(text=ru.BTN_ADDRESS, callback_data=f"addr:{master_id}")
        )
    return kb.as_markup()


def services(items: Sequence[Service], master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for service in items:
        kb.button(
            text=f"{service.title} · {fmt.money(service.price)}",
            callback_data=f"day:{service.id}",
        )
    kb.button(text=ru.BTN_BACK, callback_data=f"menu:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def days(
    service_id: int,
    master_id: int,
    available: Sequence[tuple[date, int]],
    today: date,
    *,
    limit: int = DAYS_SHOWN,
) -> InlineKeyboardMarkup:
    """Кнопка на день с числом свободных окон — видно, где просторно."""
    kb = InlineKeyboardBuilder()
    for day, count in available[:limit]:
        kb.button(
            text=f"{fmt.day_label(day, today)} · {fmt.slots_word(count)}",
            callback_data=f"time:{service_id}:{fmt.epoch_day(day)}",
        )
    kb.button(text=ru.BTN_BACK, callback_data=f"svcs:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def times(
    service_id: int, slots: Sequence[datetime], tz: ZoneInfo
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for slot in slots:
        kb.button(
            text=fmt.clock(slot, tz),
            callback_data=f"pick:{service_id}:{fmt.epoch_minutes(slot)}",
        )
    kb.adjust(TIMES_PER_ROW)
    kb.row(InlineKeyboardButton(text=ru.BTN_BACK, callback_data=f"day:{service_id}"))
    return kb.as_markup()


def confirm(service_id: int, slot: datetime) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=ru.BTN_CONFIRM,
        callback_data=f"book:{service_id}:{fmt.epoch_minutes(slot)}",
    )
    kb.button(text=ru.BTN_BACK, callback_data=f"time:{service_id}:{fmt.epoch_day(slot.date())}")
    kb.adjust(1)
    return kb.as_markup()


def after_booking(master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_MY, callback_data=f"my:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def my_bookings(
    items: Sequence[Booking], master_id: int, tz: ZoneInfo
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for booking in items:
        when = fmt.clock(booking.starts_at, tz)
        day = booking.starts_at.astimezone(tz).strftime("%d.%m")
        kb.row(
            InlineKeyboardButton(
                text=f"{ru.BTN_RESCHEDULE} {day} {when}",
                callback_data=f"rs:{booking.id.hex}",
            ),
            InlineKeyboardButton(text=ru.BTN_CANCEL, callback_data=f"cx:{booking.id.hex}"),
        )
    kb.row(InlineKeyboardButton(text=ru.BTN_BOOK, callback_data=f"svcs:{master_id}"))
    return kb.as_markup()


def reschedule_days(
    booking_id: uuid.UUID,
    master_id: int,
    available: Sequence[tuple[date, int]],
    today: date,
    *,
    limit: int = DAYS_SHOWN,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for day, count in available[:limit]:
        kb.button(
            text=f"{fmt.day_label(day, today)} · {fmt.slots_word(count)}",
            callback_data=f"rsd:{booking_id.hex}:{fmt.epoch_day(day)}",
        )
    kb.button(text=ru.BTN_BACK, callback_data=f"my:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def reschedule_times(
    booking_id: uuid.UUID, slots: Sequence[datetime], tz: ZoneInfo
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for slot in slots:
        kb.button(
            text=fmt.clock(slot, tz),
            callback_data=f"rst:{booking_id.hex}:{fmt.epoch_minutes(slot)}",
        )
    kb.adjust(TIMES_PER_ROW)
    kb.row(InlineKeyboardButton(text=ru.BTN_BACK, callback_data=f"rs:{booking_id.hex}"))
    return kb.as_markup()


def cancel_confirm(booking_id: uuid.UUID, master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_CANCEL_YES, callback_data=f"cxy:{booking_id.hex}")
    kb.button(text=ru.BTN_KEEP, callback_data=f"my:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def pick_another(master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_PICK_ANOTHER, callback_data=f"svcs:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def alternatives(
    service_id: int, slots: Sequence[datetime], tz: ZoneInfo, master_id: int
) -> InlineKeyboardMarkup:
    """Три ближайших окна сразу после проигранной гонки за слот."""
    kb = InlineKeyboardBuilder()
    today = datetime.now(tz).date()
    for slot in slots:
        kb.button(
            text=fmt.when(slot, tz, today),
            callback_data=f"pick:{service_id}:{fmt.epoch_minutes(slot)}",
        )
    kb.button(text=ru.BTN_BACK, callback_data=f"svcs:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


# ---------------------------------------------------------------- мастер


def niches(items: Sequence[tuple[str, str]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code, title in items:
        kb.button(text=title, callback_data=f"niche:{code}")
    kb.adjust(1)
    return kb.as_markup()


def price_line(service: Service) -> str:
    return ru.PRICES_ROW.format(
        title=service.title,
        price=fmt.money(Decimal(service.price)),
        duration=fmt.duration(service.duration_min),
    )


def services_admin(items: Sequence[Service]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for service in items:
        mark = "" if service.is_active else "· скрыта"
        kb.button(
            text=f"{service.title} — {fmt.money(service.price)} {mark}".strip(),
            callback_data=f"sv:{service.id}",
        )
    kb.button(text=ru.BTN_ADD_SERVICE, callback_data="svnew")
    kb.adjust(1)
    return kb.as_markup()


def service_card(service: Service) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text=ru.BTN_PRICE, callback_data=f"svp:{service.id}"),
        InlineKeyboardButton(text=ru.BTN_DURATION, callback_data=f"svd:{service.id}"),
    )
    kb.row(
        InlineKeyboardButton(text=ru.BTN_BUFFER, callback_data=f"svb:{service.id}"),
        InlineKeyboardButton(text=ru.BTN_CYCLE, callback_data=f"svc:{service.id}"),
    )
    kb.row(
        InlineKeyboardButton(text=ru.BTN_DESCRIPTION, callback_data=f"svt:{service.id}")
    )
    kb.row(
        InlineKeyboardButton(
            text=ru.BTN_SHOW if not service.is_active else ru.BTN_HIDE,
            callback_data=f"svx:{service.id}",
        )
    )
    kb.row(InlineKeyboardButton(text=ru.BTN_BACK, callback_data="svlist"))
    return kb.as_markup()


def hours_admin() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for weekday in range(7):
        kb.button(
            text=fmt.WEEKDAYS_SHORT[weekday].upper(), callback_data=f"hd:{weekday}"
        )
    kb.adjust(7)
    return kb.as_markup()


def clients_list(rows: Sequence[tuple[object, object]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for link, client in rows:
        visits = getattr(link, "visits_count", 0)
        kb.button(
            text=f"{client.name} · {visits}",
            callback_data=f"cl:{client.id}",
        )
    kb.adjust(1)
    return kb.as_markup()


def client_card(client_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_NOTE, callback_data=f"cln:{client_id}")
    kb.button(text=ru.BTN_BACK, callback_data="cllist")
    kb.adjust(1)
    return kb.as_markup()


def day_closing(
    bookings: Sequence[Booking], attended: set[str], names: dict[int, str], tz: ZoneInfo
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for booking in bookings:
        mark = "☑" if booking.id.hex in attended else "☐"
        kb.button(
            text=f"{mark} {fmt.clock(booking.starts_at, tz)} {names.get(booking.client_id, '')}",
            callback_data=f"cls:{booking.id.hex}",
        )
    kb.button(text=ru.BTN_SAVE, callback_data="clsave")
    kb.adjust(1)
    return kb.as_markup()


def payment_method() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_ALL_TRANSFER, callback_data="pay:transfer")
    kb.button(text=ru.BTN_ALL_CASH, callback_data="pay:cash")
    kb.button(text=ru.BTN_NOT_PAID, callback_data="pay:none")
    kb.adjust(1)
    return kb.as_markup()


def money_screen() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_SOURCES, callback_data="msrc")
    kb.button(text=ru.BTN_SET_PLAN, callback_data="mplan")
    kb.adjust(1)
    return kb.as_markup()


def reminder(booking_id: uuid.UUID) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text=ru.BTN_WILL_COME, callback_data=f"cf:{booking_id.hex}"),
        InlineKeyboardButton(text=ru.BTN_RESCHEDULE, callback_data=f"rs:{booking_id.hex}"),
    )
    kb.row(InlineKeyboardButton(text=ru.BTN_CANT_COME, callback_data=f"cx:{booking_id.hex}"))
    return kb.as_markup()


def review(booking_id: uuid.UUID) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for rating in range(1, 6):
        kb.button(text="⭐" * rating, callback_data=f"rv:{booking_id.hex}:{rating}")
    kb.adjust(5)
    return kb.as_markup()


def reactivation(service_id: int, master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_SIGN_UP, callback_data=f"day:{service_id}")
    kb.button(text=ru.BTN_BOOK, callback_data=f"svcs:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def waitlist_join(service_id: int, master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_JOIN_WAITLIST, callback_data=f"wl:{service_id}")
    kb.button(text=ru.BTN_BACK, callback_data=f"svcs:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def waitlist_offer(entry_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text=ru.BTN_TAKE_SLOT, callback_data=f"wla:{entry_id}"),
        InlineKeyboardButton(text=ru.BTN_SKIP_SLOT, callback_data=f"wls:{entry_id}"),
    )
    return kb.as_markup()


def start_choice() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_I_AM_CLIENT, callback_data="who:client")
    kb.button(text=ru.BTN_I_AM_MASTER, callback_data="who:master")
    kb.adjust(1)
    return kb.as_markup()


def pitch(trial_days: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=ru.BTN_TRY_FREE.format(days=trial_days), callback_data="signup"
    )
    kb.adjust(1)
    return kb.as_markup()


def profile() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_EDIT_NAME, callback_data="pf:name")
    kb.button(text=ru.BTN_EDIT_CITY, callback_data="pf:city")
    kb.button(text=ru.BTN_EDIT_ADDRESS, callback_data="pf:address")
    kb.button(text=ru.BTN_EDIT_DIRECTIONS, callback_data="pf:directions")
    kb.button(text=ru.BTN_EDIT_PHONE, callback_data="pf:phone")
    kb.button(text=ru.BTN_SUBSCRIPTION, callback_data="pf:sub")
    kb.adjust(2)
    return kb.as_markup()


def hours_grid(weekday: int, selected: set[int]) -> InlineKeyboardMarkup:
    """Сетка часов: мастер отмечает, когда работает.

    Подряд отмеченные часы склеятся в один интервал, пропуск между ними —
    это обед. Так расписание задаётся пальцем, а не текстом.
    """
    kb = InlineKeyboardBuilder()
    for hour in range(parsing.GRID_FIRST_HOUR, parsing.GRID_LAST_HOUR + 1):
        mark = "🟢" if hour in selected else "🔴"
        kb.button(text=f"{mark} {hour:02d}", callback_data=f"hh:{weekday}:{hour}")
    kb.adjust(4)

    kb.row(
        InlineKeyboardButton(text=ru.BTN_WHOLE_DAY, callback_data=f"hall:{weekday}"),
        InlineKeyboardButton(text=ru.BTN_DAY_OFF, callback_data=f"hoff:{weekday}"),
    )
    kb.row(
        InlineKeyboardButton(text=ru.BTN_SAVE, callback_data=f"hsave:{weekday}"),
        InlineKeyboardButton(text=ru.BTN_BACK, callback_data="hlist"),
    )
    return kb.as_markup()


def showcase() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_PHOTO_PLACE, callback_data="ph:place")
    kb.button(text=ru.BTN_PHOTO_DIRECTIONS, callback_data="ph:directions")
    kb.button(text=ru.BTN_PHOTO_WORK, callback_data="ph:work")
    kb.button(text=ru.BTN_ABOUT_EDIT, callback_data="ph:about")
    kb.adjust(2)
    return kb.as_markup()


def photo_section(kind: str, *, has_photos: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if has_photos:
        kb.button(text=ru.BTN_CLEAR_PHOTOS, callback_data=f"phdel:{kind}")
    kb.button(text=ru.BTN_BACK, callback_data="showcase")
    kb.adjust(1)
    return kb.as_markup()


def admin_masters(rows: Sequence[dict]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for row in rows:
        master = row["master"]
        kb.button(text=f"{master.name} · {master.slug}", callback_data=f"am:{master.id}")
    kb.adjust(1)
    return kb.as_markup()


def admin_master_card(master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_BACK, callback_data="amlist")
    kb.adjust(1)
    return kb.as_markup()


def admin_delete_confirm(master_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_DELETE_YES, callback_data=f"amdel:{master_id}")
    kb.button(text=ru.BTN_KEEP, callback_data=f"am:{master_id}")
    kb.adjust(1)
    return kb.as_markup()


def master_duration(
    booking_id: uuid.UUID, options: list[int], current: int
) -> InlineKeyboardMarkup:
    """Лесенка длительностей. Галочка — то, что стоит сейчас."""
    kb = InlineKeyboardBuilder()
    for minutes in options:
        mark = " ✓" if minutes == current else ""
        kb.button(
            text=f"{fmt.duration(minutes)}{mark}",
            callback_data=f"bcf:{booking_id.hex}:{minutes}",
        )
    kb.adjust(4)
    return kb.as_markup()


def master_buffer(
    booking_id: uuid.UUID, options: list[int], current: int
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for minutes in options:
        label = ru.BTN_NO_BUFFER if minutes == 0 else fmt.duration(minutes)
        mark = " ✓" if minutes == current else ""
        kb.button(text=f"{label}{mark}", callback_data=f"bbf:{booking_id.hex}:{minutes}")
    kb.adjust(4)
    return kb.as_markup()


def day_bookings(bookings, tz, names: dict) -> InlineKeyboardMarkup:
    """Каждая запись дня — кнопка: иначе мастеру некуда нажать."""
    kb = InlineKeyboardBuilder()
    for booking in bookings:
        kb.button(
            text=f"{fmt.clock(booking.starts_at, tz)} · {names.get(booking.client_id, '—')}",
            callback_data=f"bk:{booking.id.hex}",
        )
    kb.button(text=ru.BTN_ADD_BOOKING, callback_data="abadd")
    kb.adjust(1)
    return kb.as_markup()


def master_booking(booking_id: uuid.UUID) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_CHANGE_TIME, callback_data=f"bkt:{booking_id.hex}")
    kb.button(text=ru.BTN_ASK_MOVE, callback_data=f"bkm:{booking_id.hex}")
    kb.button(text=ru.BTN_CANCEL_BOOKING, callback_data=f"bkx:{booking_id.hex}")
    kb.adjust(1)
    return kb.as_markup()


def master_cancel_confirm(booking_id: uuid.UUID) -> InlineKeyboardMarkup:
    """Причина решает судьбу времени, поэтому спрашиваем её кнопкой."""
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_CLIENT_WONT_COME, callback_data=f"bkxc:{booking_id.hex}")
    kb.button(text=ru.BTN_I_CANNOT, callback_data=f"bkxm:{booking_id.hex}")
    kb.button(text=ru.BTN_KEEP, callback_data=f"bk:{booking_id.hex}")
    kb.adjust(1)
    return kb.as_markup()


def client_reschedule(booking_id: uuid.UUID) -> InlineKeyboardMarkup:
    """Просьба мастера перенести ведёт в тот же выбор времени, что и обычно."""
    kb = InlineKeyboardBuilder()
    kb.button(text=ru.BTN_RESCHEDULE, callback_data=f"rs:{booking_id.hex}")
    kb.adjust(1)
    return kb.as_markup()


#: Кнопок под списком: длинный столбец листать неудобно.
BOOKINGS_TAPPABLE = 25

def add_clients(rows: Sequence[tuple[object, object]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for _link, client in rows:
        mark = "" if client.tg_user_id else " ·"
        kb.button(text=f"{client.name}{mark}", callback_data=f"abc:{client.id}")
    kb.button(text=ru.BTN_NEW_CLIENT, callback_data="abnew")
    kb.adjust(1)
    return kb.as_markup()


def add_services(items: Sequence[Service]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for service in items:
        kb.button(
            text=f"{service.title} · {fmt.money(service.price)}",
            callback_data=f"abs:{service.id}",
        )
    kb.adjust(1)
    return kb.as_markup()


def add_days(available: Sequence[tuple[date, int]], today: date) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for day, _count in available[:DAYS_SHOWN]:
        kb.button(
            text=fmt.day_label(day, today), callback_data=f"abd:{fmt.epoch_day(day)}"
        )
    kb.adjust(1)
    return kb.as_markup()


def add_times(slots: Sequence[datetime], tz: ZoneInfo) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for slot in slots:
        kb.button(
            text=fmt.clock(slot, tz), callback_data=f"abt:{fmt.epoch_minutes(slot)}"
        )
    kb.adjust(TIMES_PER_ROW)
    return kb.as_markup()


def all_bookings(bookings, tz, names: dict, today: date) -> InlineKeyboardMarkup:
    """То же, что кнопки дня, но с датой: список идёт через несколько дней."""
    kb = InlineKeyboardBuilder()
    for booking in bookings[:BOOKINGS_TAPPABLE]:
        local = booking.starts_at.astimezone(tz)
        when = fmt.clock(booking.starts_at, tz) if local.date() == today else (
            f"{local.day:02d}.{local.month:02d} {fmt.clock(booking.starts_at, tz)}"
        )
        kb.button(
            text=f"{when} · {names.get(booking.client_id, '—')}",
            callback_data=f"bk:{booking.id.hex}",
        )
    kb.button(text=ru.BTN_ADD_BOOKING, callback_data="abadd")
    kb.adjust(1)
    return kb.as_markup()


def close_menu(days: Sequence[tuple[date, int, bool]], today: date) -> InlineKeyboardMarkup:
    """Дни для закрытия сверху, отрезки для подсчёта снизу."""
    kb = InlineKeyboardBuilder()
    for day, count, closed in days:
        template = ru.CLOSE_DAY_ROW_DONE if closed else ru.CLOSE_DAY_ROW_OPEN
        kb.button(
            text=template.format(
                day=fmt.day_label(day, today),
                count=f"{count} {fmt.plural(count, 'запись', 'записи', 'записей')}",
            ),
            callback_data=f"clday:{fmt.epoch_day(day)}",
        )
    kb.button(text=ru.BTN_OTHER_DATE, callback_data="clother")
    kb.adjust(1)
    kb.row(
        InlineKeyboardButton(text=ru.BTN_WEEK, callback_data="clsum:w"),
        InlineKeyboardButton(text=ru.BTN_MONTH, callback_data="clsum:m"),
    )
    kb.row(InlineKeyboardButton(text=ru.BTN_OWN_PERIOD, callback_data="clsum:own"))
    return kb.as_markup()
