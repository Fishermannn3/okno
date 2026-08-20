from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage

from app.bot.handlers import (
    admin,
    automation,
    client,
    common,
    confirm,
    master,
    master_add,
    master_edit,
    master_money,
    showcase,
    signup,
)
from app.bot.security import ThrottleMiddleware
from app.config import settings
from app.db.middleware import DbSessionMiddleware
from app.logging_setup import get_logger

log = get_logger(__name__)


def build_bot() -> Bot:
    return Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


async def build_storage() -> BaseStorage:
    """Redis для состояний диалога; память — запасной вариант для разработки.

    Проверяем связь сразу: RedisStorage подключается лениво, и без пинга
    падение всплыло бы посреди онбординга мастера.
    """
    try:
        storage = RedisStorage.from_url(settings.redis_url)
        await storage.redis.ping()
    except Exception as exc:  # noqa: BLE001
        log.warning("redis_unavailable", error=type(exc).__name__, fallback="memory")
        return MemoryStorage()
    log.info("fsm_storage", kind="redis")
    return storage


#: Роутеры aiogram — модульные синглтоны: второй Dispatcher их уже не примет.
#: Диспетчер в процессе всё равно один, поэтому собираем его ровно раз.
_dispatcher: Dispatcher | None = None


async def build_dispatcher() -> Dispatcher:
    global _dispatcher
    if _dispatcher is not None:
        return _dispatcher

    dp = Dispatcher(storage=await build_storage())

    throttle = ThrottleMiddleware()
    dp.message.middleware(throttle)
    dp.callback_query.middleware(throttle)

    session_middleware = DbSessionMiddleware()
    dp.message.middleware(session_middleware)
    dp.callback_query.middleware(session_middleware)

    # Порядок важен: мастер перехватывает свои команды и состояния онбординга.
    dp.include_router(admin.router)
    dp.include_router(signup.router)
    dp.include_router(master.router)
    dp.include_router(master_add.router)
    dp.include_router(master_edit.router)
    dp.include_router(showcase.router)
    dp.include_router(master_money.router)
    dp.include_router(common.router)
    dp.include_router(confirm.router)
    dp.include_router(automation.router)
    dp.include_router(client.router)

    _dispatcher = dp
    return dp
