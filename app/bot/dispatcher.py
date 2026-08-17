from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage

from app.bot.handlers import start
from app.config import settings
from app.logging_setup import get_logger

log = get_logger(__name__)


def build_bot() -> Bot:
    return Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def build_storage():
    """Redis для состояний диалогов; память — только чтобы поднять локально без Redis."""
    try:
        return RedisStorage.from_url(settings.redis_url)
    except Exception as exc:  # noqa: BLE001 — падать из-за FSM-хранилища не хотим
        log.warning("redis_storage_unavailable", error=str(exc))
        return MemoryStorage()


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=build_storage())
    dp.include_router(start.router)
    return dp
