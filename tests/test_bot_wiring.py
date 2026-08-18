import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.bot import keyboards as kb
from app.bot.dispatcher import build_dispatcher
from app.db.models import Booking, Service

MSK = ZoneInfo("Europe/Moscow")
CALLBACK_LIMIT = 64  # жёсткий предел Telegram


def service(sid: int = 12) -> Service:
    return Service(
        id=sid,
        master_id=1,
        title="Маникюр + покрытие",
        price=Decimal("2200"),
        duration_min=90,
        buffer_min=15,
        is_active=True,
        sort_order=0,
    )


def booking() -> Booking:
    return Booking(
        id=uuid.uuid4(),
        master_id=1,
        client_id=1,
        service_id=12,
        starts_at=datetime(2026, 8, 18, 12, tzinfo=UTC),
        ends_at=datetime(2026, 8, 18, 13, 45, tzinfo=UTC),
        business_date=date(2026, 8, 18),
        price_amount=Decimal("2200"),
    )


def all_callback_data(markup) -> list[str]:
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    ]


def test_every_callback_fits_the_telegram_limit():
    """Слишком длинный callback_data Telegram молча не принимает — кнопка мертва."""
    slot = datetime(2026, 8, 18, 12, tzinfo=UTC)
    markups = [
        kb.master_menu(999_999_999, has_address=True),
        kb.services([service()], 999_999_999),
        kb.days(12, 999_999_999, [(date(2026, 8, 18), 5)], date(2026, 8, 18)),
        kb.times(12, [slot], MSK),
        kb.confirm(12, slot),
        kb.after_booking(999_999_999),
        kb.my_bookings([booking()], 999_999_999, MSK),
        kb.reschedule_days(uuid.uuid4(), 999_999_999, [(date(2026, 8, 18), 5)], date(2026, 8, 18)),
        kb.reschedule_times(uuid.uuid4(), [slot], MSK),
        kb.cancel_confirm(uuid.uuid4(), 999_999_999),
        kb.pick_another(999_999_999),
        kb.alternatives(12, [slot], MSK, 999_999_999),
        kb.niches([("nails", "Ногти")]),
        kb.services_admin([service()]),
        kb.service_card(service()),
        kb.hours_admin(),
        kb.hours_grid(0, {10, 11, 15}),
        kb.client_card(999_999_999),
        kb.day_closing([booking()], {booking().id.hex}, {1: "Мария"}, MSK),
        kb.payment_method(),
        kb.money_screen(),
        kb.reminder(uuid.uuid4()),
        kb.review(uuid.uuid4()),
        kb.reactivation(12, 999_999_999),
        kb.waitlist_join(12, 999_999_999),
        kb.waitlist_offer(999_999_999),
    ]
    for markup in markups:
        for data in all_callback_data(markup):
            assert len(data.encode()) <= CALLBACK_LIMIT, data


async def test_dispatcher_can_be_built_more_than_once():
    """Роутеры aiogram — синглтоны; повторная сборка не должна падать."""
    first = await build_dispatcher()
    second = await build_dispatcher()
    assert first is second


async def test_every_callback_prefix_has_a_handler():
    """Кнопка без обработчика выглядит как зависший бот."""
    dispatcher = await build_dispatcher()
    registered = {
        handler.callback.__name__
        for router in dispatcher.sub_routers
        for handler in router.callback_query.handlers
    }
    expected = {
        "show_menu",
        "show_address",
        "choose_service",
        "choose_day",
        "choose_time",
        "confirm_slot",
        "make_booking",
        "my_bookings",
        "ask_cancel",
        "do_cancel",
        "reschedule_pick_day",
        "reschedule_pick_time",
        "do_reschedule",
        "onboard_niche",
        "show_service",
        "ask_price",
        "ask_duration",
        "toggle_service",
        "ask_buffer",
        "ask_cycle",
        "ask_description",
        "ask_new_title",
        "show_hours",
        "open_hours_grid",
        "toggle_hour",
        "save_hours_grid",
        "show_clients",
        "show_client",
        "ask_note",
        "toggle_attendance",
        "ask_payment",
        "finish_closing",
        "show_sources",
        "ask_plan",
        "confirm",
        "save_rating",
        "join_waitlist",
        "accept_offer",
        "skip_offer",
    }
    assert expected <= registered


def test_time_buttons_show_master_local_clock():
    slot = datetime(2026, 8, 18, 12, tzinfo=UTC)  # 15:00 МСК
    labels = [b.text for row in kb.times(12, [slot], MSK).inline_keyboard for b in row]
    assert "15:00" in labels


def test_client_menu_does_not_leak_master_commands():
    """Клиентка, открывшая бот по ссылке, не должна видеть /money и /clients."""
    from app.bot import commands

    client_names = {c.command for c in commands.CLIENT_COMMANDS}
    master_names = {c.command for c in commands.MASTER_COMMANDS}

    assert client_names == {"start"}
    assert not (client_names & master_names)
    assert {"money", "clients", "close", "prices"} <= master_names


def test_hours_grid_covers_a_working_day():
    import re

    from app.domain import parsing

    markup = kb.hours_grid(0, {10, 11, 12})
    labels = [b.text for row in markup.inline_keyboard for b in row]
    hour_button = re.compile(r"^\S \d{2}$")
    hours_shown = [x for x in labels if hour_button.match(x)]

    assert len(hours_shown) == parsing.GRID_LAST_HOUR - parsing.GRID_FIRST_HOUR + 1
    assert sum(1 for x in hours_shown if x.startswith("🟢")) == 3


def test_every_referenced_text_exists():
    """Ссылка на несуществующую строку падает только когда её увидит человек.

    Тест ловит опечатки и забытые тексты на этапе прогона, а не в чате
    с клиенткой.
    """
    import re
    from pathlib import Path

    from app.texts import ru

    root = Path(__file__).resolve().parent.parent / "app"
    used: set[str] = set()
    for path in root.rglob("*.py"):
        used.update(re.findall(r"\bru\.([A-Z][A-Z0-9_]+)", path.read_text(encoding="utf-8")))

    missing = sorted(name for name in used if not hasattr(ru, name))
    assert not missing, f"нет в app/texts/ru.py: {missing}"


def test_no_user_facing_strings_outside_texts():
    """Все фразы бота живут в одном файле — иначе их не найти и не поправить."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "app"
    cyrillic_literal = re.compile(r'^\s*(?:await\s+)?[a-z_.]*(?:answer|edit_text)\(\s*"[А-Яа-я]')

    offenders = []
    for path in root.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if cyrillic_literal.match(line):
                offenders.append(f"{path.name}:{number}")

    assert not offenders, f"текст в коде вместо texts/ru.py: {offenders}"
