"""Точка входа: /start и разбор ссылки, по которой пришёл человек."""

from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.handlers.client import master_card, master_menu_for
from app.bot.handlers.master import link_for
from app.db import repo
from app.domain.deeplink import StartKind, parse_start_payload
from app.logging_setup import get_logger
from app.texts import ru

log = get_logger(__name__)
router = Router(name="common")


@router.message(CommandStart(deep_link=True))
@router.message(CommandStart())
async def cmd_start(
    message: Message, command: CommandObject, session: AsyncSession
) -> None:
    payload = parse_start_payload(command.args)
    log.info(
        "start",
        tg_user_id=message.from_user.id,
        kind=payload.kind,
        slug=payload.master_slug,
    )

    if payload.kind in (StartKind.master, StartKind.referral):
        await _greet_client(message, session, payload)
        return

    if payload.kind is StartKind.unknown:
        await message.answer(ru.START_UNKNOWN_LINK)
        return

    # Без ссылки: мастеру показываем кабинет, остальным — объяснение.
    master = await repo.master_by_tg(session, message.from_user.id)
    if master is not None:
        await message.answer(ru.MASTER_MENU)
        await message.answer(ru.MASTER_LINK.format(link=link_for(master.slug)))
        return

    await message.answer(ru.START_CHOICE, reply_markup=kb.start_choice())


async def _greet_client(message: Message, session: AsyncSession, payload) -> None:
    master = await repo.master_by_slug(session, payload.master_slug)
    if master is None or not master.is_active:
        await message.answer(ru.MASTER_NOT_FOUND)
        return

    client = await repo.upsert_client(
        session,
        tg_user_id=message.from_user.id,
        name=message.from_user.full_name,
        username=message.from_user.username,
    )
    link = await repo.upsert_link(session, master.id, client.id)

    prefix = ""
    if payload.kind is StartKind.referral and link.invited_by_client_id is None:
        inviter = await repo.link_of_ref_code(session, master.id, payload.ref_code)
        if inviter is not None and inviter.client_id != client.id:
            link.invited_by_client_id = inviter.client_id
            prefix = ru.REFERRAL_WELCOME

    await message.answer(
        prefix + master_card(master),
        reply_markup=await master_menu_for(session, master),
    )


@router.message(Command("ping"))
async def cmd_ping(message: Message) -> None:
    await message.answer(ru.PING)


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    """Нужен один раз — вписать свой id в ADMIN_IDS."""
    await message.answer(ru.YOUR_ID.format(id=message.from_user.id))
