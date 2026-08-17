"""Разбор deep-link-payload из /start.

Форматы (ограничение Telegram: до 64 символов, алфавит A-Z a-z 0-9 _ -):

    m_<slug>            вход клиента к мастеру
    r_<slug>_<code>     реферальная ссылка клиента
    b_<booking_id>      прямая ссылка на запись
"""

import re
from dataclasses import dataclass
from enum import StrEnum

MAX_PAYLOAD_LEN = 64
_ALLOWED = re.compile(r"^[A-Za-z0-9_-]+$")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{1,30}[a-z0-9]$")
_REF_CODE = re.compile(r"^[A-Z0-9]{4,12}$")


class StartKind(StrEnum):
    none = "none"
    master = "master"
    referral = "referral"
    booking = "booking"
    unknown = "unknown"


@dataclass(frozen=True, slots=True)
class StartPayload:
    kind: StartKind
    master_slug: str | None = None
    ref_code: str | None = None
    booking_id: str | None = None
    raw: str = ""


def parse_start_payload(raw: str | None) -> StartPayload:
    """Никогда не бросает: непонятный payload — это kind=unknown, а не ошибка."""
    if not raw:
        return StartPayload(StartKind.none)

    raw = raw.strip()
    if len(raw) > MAX_PAYLOAD_LEN or not _ALLOWED.match(raw):
        return StartPayload(StartKind.unknown, raw=raw)

    prefix, sep, rest = raw.partition("_")
    if not sep or not rest:
        return StartPayload(StartKind.unknown, raw=raw)

    if prefix == "m":
        if _SLUG.match(rest):
            return StartPayload(StartKind.master, master_slug=rest, raw=raw)
        return StartPayload(StartKind.unknown, raw=raw)

    if prefix == "r":
        # Код реферала — только заглавные и цифры, поэтому slug отделяется справа.
        slug, sep2, code = rest.rpartition("_")
        if sep2 and _SLUG.match(slug) and _REF_CODE.match(code):
            return StartPayload(StartKind.referral, master_slug=slug, ref_code=code, raw=raw)
        return StartPayload(StartKind.unknown, raw=raw)

    if prefix == "b":
        if len(rest) <= 36:
            return StartPayload(StartKind.booking, booking_id=rest, raw=raw)
        return StartPayload(StartKind.unknown, raw=raw)

    return StartPayload(StartKind.unknown, raw=raw)


def master_link(bot_username: str, slug: str) -> str:
    return f"https://t.me/{bot_username}?start=m_{slug}"


def referral_link(bot_username: str, slug: str, ref_code: str) -> str:
    return f"https://t.me/{bot_username}?start=r_{slug}_{ref_code}"
