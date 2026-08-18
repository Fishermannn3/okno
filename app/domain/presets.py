"""Стартовые наборы услуг по нишам.

Мастер не должен вводить прайс с нуля: она выбирает нишу, получает готовые
услуги и правит цены. Цикл повтора здесь — основа реактивации на этапе 5.
"""

from dataclasses import dataclass
from datetime import time


@dataclass(frozen=True, slots=True)
class ServicePreset:
    title: str
    price: int
    duration_min: int
    buffer_min: int
    cycle_days: int


@dataclass(frozen=True, slots=True)
class NichePreset:
    code: str
    title: str
    services: tuple[ServicePreset, ...]


NICHES: dict[str, NichePreset] = {
    "nails": NichePreset(
        code="nails",
        title="Ногти",
        services=(
            ServicePreset("Маникюр", 1500, 60, 15, 24),
            ServicePreset("Маникюр + покрытие", 2200, 90, 15, 24),
            ServicePreset("Наращивание", 3000, 150, 20, 28),
            ServicePreset("Коррекция", 2500, 120, 20, 28),
            ServicePreset("Снятие", 500, 30, 10, 0),
        ),
    ),
    "brows": NichePreset(
        code="brows",
        title="Брови и ресницы",
        services=(
            ServicePreset("Коррекция бровей", 800, 30, 10, 28),
            ServicePreset("Окрашивание бровей", 1200, 45, 10, 30),
            ServicePreset("Ламинирование бровей", 2000, 60, 15, 42),
            ServicePreset("Наращивание ресниц", 2500, 120, 20, 21),
            ServicePreset("Коррекция ресниц", 1800, 90, 20, 21),
        ),
    ),
    "hair": NichePreset(
        code="hair",
        title="Волосы",
        services=(
            ServicePreset("Стрижка", 2000, 60, 15, 42),
            ServicePreset("Окрашивание корней", 4000, 120, 20, 35),
            ServicePreset("Сложное окрашивание", 8000, 240, 30, 60),
            ServicePreset("Укладка", 1500, 45, 15, 0),
        ),
    ),
    "cosmet": NichePreset(
        code="cosmet",
        title="Косметология",
        services=(
            ServicePreset("Чистка лица", 3500, 90, 20, 30),
            ServicePreset("Пилинг", 3000, 60, 20, 28),
            ServicePreset("Уходовая процедура", 2500, 60, 15, 30),
        ),
    ),
}

#: Расписание по умолчанию: будни с 10 до 20, суббота короче, воскресенье выходной.
DEFAULT_WORKING_HOURS: dict[int, tuple[tuple[time, time], ...]] = {
    0: ((time(10, 0), time(20, 0)),),
    1: ((time(10, 0), time(20, 0)),),
    2: ((time(10, 0), time(20, 0)),),
    3: ((time(10, 0), time(20, 0)),),
    4: ((time(10, 0), time(20, 0)),),
    5: ((time(11, 0), time(18, 0)),),
}

#: Крупные города — чтобы не спрашивать часовой пояс словами.
CITY_TIMEZONES: dict[str, str] = {
    "москва": "Europe/Moscow",
    "санкт-петербург": "Europe/Moscow",
    "петербург": "Europe/Moscow",
    "спб": "Europe/Moscow",
    "казань": "Europe/Moscow",
    "нижний новгород": "Europe/Moscow",
    "ростов-на-дону": "Europe/Moscow",
    "краснодар": "Europe/Moscow",
    "воронеж": "Europe/Moscow",
    "сочи": "Europe/Moscow",
    "калининград": "Europe/Kaliningrad",
    "самара": "Europe/Samara",
    "саратов": "Europe/Saratov",
    "ижевск": "Europe/Samara",
    "екатеринбург": "Asia/Yekaterinburg",
    "челябинск": "Asia/Yekaterinburg",
    "пермь": "Asia/Yekaterinburg",
    "уфа": "Asia/Yekaterinburg",
    "тюмень": "Asia/Yekaterinburg",
    "омск": "Asia/Omsk",
    "новосибирск": "Asia/Novosibirsk",
    "барнаул": "Asia/Barnaul",
    "томск": "Asia/Tomsk",
    "кемерово": "Asia/Novokuznetsk",
    "красноярск": "Asia/Krasnoyarsk",
    "иркутск": "Asia/Irkutsk",
    "якутск": "Asia/Yakutsk",
    "хабаровск": "Asia/Vladivostok",
    "владивосток": "Asia/Vladivostok",
    "минск": "Europe/Minsk",
    "алматы": "Asia/Almaty",
    "астана": "Asia/Almaty",
    "ташкент": "Asia/Tashkent",
    "тбилиси": "Asia/Tbilisi",
    "ереван": "Asia/Yerevan",
    "баку": "Asia/Baku",
}


def timezone_for_city(city: str, default: str = "Europe/Moscow") -> str:
    return CITY_TIMEZONES.get(city.strip().lower(), default)
