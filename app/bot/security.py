"""Ограничение частоты и проверка доступа к данным мастера.

Ссылка мастера публична по замыслу, а вот идентификаторы услуг и мастеров
последовательные. Без проверки их можно перебрать и вытащить чужой адрес —
для мастера, работающего на дому, это адрес квартиры.
"""

import time as clock
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repo
from app.logging_setup import get_logger
from app.texts import ru

log = get_logger(__name__)

#: Живой человек столько не нажимает. Порог с большим запасом.
MAX_EVENTS = 20
WINDOW_SEC = 10.0


class ThrottleMiddleware(BaseMiddleware):
    """Скользящее окно на пользователя. Память процесса — этого достаточно:
    цель не в защите от ботнета, а в том, чтобы один человек не завалил бота."""

    def __init__(self) -> None:
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        now = clock.monotonic()
        hits = self._hits[user.id]
        while hits and now - hits[0] > WINDOW_SEC:
            hits.popleft()

        if len(hits) >= MAX_EVENTS:
            log.warning("throttled", tg_user_id=user.id)
            if isinstance(event, CallbackQuery):
                await event.answer(ru.TOO_FAST, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(ru.TOO_FAST)
            return None

        hits.append(now)
        return await handler(event, data)


async def has_access(
    session: AsyncSession, tg_user_id: int, master_id: int
) -> bool:
    """Видеть данные мастера может тот, кто пришёл по его ссылке, и он сам.

    Связь заводится при переходе по ссылке, поэтому перебор идентификаторов
    посторонним ничего не даёт.
    """
    master = await repo.master_by_tg(session, tg_user_id)
    if master is not None and master.id == master_id:
        return True

    client = await repo.client_by_tg(session, tg_user_id)
    if client is None:
        return False
    return await repo.link_of(session, master_id, client.id) is not None
