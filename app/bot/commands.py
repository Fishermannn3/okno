"""Меню команд: клиент и мастер видят разное.

Список команд в Telegram общий для всех, если не разделить его областями.
Без этого клиентка, открывшая бот по ссылке, видит в меню /money и /clients —
чужой кабинет, в который она всё равно не попадёт, но выглядит это как
дыра в приложении.
"""

from aiogram import Bot
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

from app.logging_setup import get_logger

log = get_logger(__name__)

CLIENT_COMMANDS = [
    BotCommand(command="start", description="Начать"),
]

MASTER_COMMANDS = [
    BotCommand(command="add", description="Записать клиента"),
    BotCommand(command="today", description="Записи на сегодня"),
    BotCommand(command="tomorrow", description="Записи на завтра"),
    BotCommand(command="all", description="Все записи"),
    BotCommand(command="close", description="Закрыть день"),
    BotCommand(command="money", description="Деньги и план"),
    BotCommand(command="prices", description="Услуги и цены"),
    BotCommand(command="hours", description="Часы работы"),
    BotCommand(command="off", description="Выходной или отпуск"),
    BotCommand(command="clients", description="База клиентов"),
    BotCommand(command="profile", description="Профиль и адрес"),
    BotCommand(command="showcase", description="Витрина: фото и о себе"),
    BotCommand(command="link", description="Ссылка для клиентов"),
    BotCommand(command="subscription", description="Подписка"),
    BotCommand(command="menu", description="Все команды"),
]


async def apply_default(bot: Bot) -> None:
    await bot.set_my_commands(CLIENT_COMMANDS, scope=BotCommandScopeDefault())


async def apply_for_master(bot: Bot, tg_user_id: int) -> None:
    try:
        await bot.set_my_commands(
            MASTER_COMMANDS, scope=BotCommandScopeChat(chat_id=tg_user_id)
        )
    except Exception as exc:  # noqa: BLE001 — меню не стоит падения регистрации
        log.warning("commands_not_set", tg_user_id=tg_user_id, error=str(exc))
