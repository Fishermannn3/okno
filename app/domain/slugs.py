"""Ссылка мастера. Из имени делаем короткий латинский slug."""

import re
import secrets

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

_REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # без похожих 0/O и 1/I


def slugify(text: str, fallback: str = "master") -> str:
    lowered = "".join(_TRANSLIT.get(ch, ch) for ch in text.lower())
    cleaned = re.sub(r"[^a-z0-9]+", "_", lowered).strip("_")
    cleaned = re.sub(r"_{2,}", "_", cleaned)[:24]
    if len(cleaned) < 3:
        cleaned = fallback
    return cleaned


def unique_slug(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    for n in range(2, 100):
        candidate = f"{base}{n}"
        if candidate not in taken:
            return candidate
    return f"{base}_{secrets.token_hex(2)}"


def new_ref_code(length: int = 5) -> str:
    return "".join(secrets.choice(_REF_ALPHABET) for _ in range(length))
