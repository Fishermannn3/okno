from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from app.domain.deeplink import StartKind, parse_start_payload
from app.logging_setup import get_logger
from app.texts import ru

log = get_logger(__name__)
router = Router(name="start")


@router.message(CommandStart(deep_link=True))
@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    payload = parse_start_payload(command.args)
    log.info(
        "start",
        tg_user_id=message.from_user.id if message.from_user else None,
        kind=payload.kind,
        slug=payload.master_slug,
    )

    match payload.kind:
        case StartKind.master:
            text = ru.START_CLIENT.format(master=payload.master_slug)
        case StartKind.referral:
            text = ru.START_REFERRAL.format(master=payload.master_slug)
        case StartKind.booking:
            text = ru.BOOKING_LINK_SOON
        case StartKind.unknown:
            text = ru.START_UNKNOWN_LINK
        case _:
            text = ru.START_NO_MASTER

    await message.answer(text)


@router.message(Command("ping"))
async def cmd_ping(message: Message) -> None:
    await message.answer(ru.PING)
