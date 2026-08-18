"""Витрина мастера: фото места, дороги, работ и рассказ о материалах.

Это то, что клиент видит до записи. Фото хранятся идентификатором Telegram —
он же их и отдаёт, поэтому хранилище файлов не нужно, а место не расходуется.
"""

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.db import repo
from app.db.models import Master
from app.logging_setup import get_logger
from app.texts import ru

log = get_logger(__name__)
router = Router(name="showcase")

PROMPTS = {
    "place": ru.ASK_PHOTO_PLACE,
    "directions": ru.ASK_PHOTO_DIRECTIONS,
    "work": ru.ASK_PHOTO_WORK,
}


class Showcase(StatesGroup):
    photos = State()
    about = State()


async def _master(event, session: AsyncSession) -> Master | None:
    return await repo.master_by_tg(session, event.from_user.id)


async def _showcase_text(session: AsyncSession, master: Master) -> str:
    counts = await repo.photo_counts(session, master.id)

    def label(kind: str) -> str:
        n = counts.get(kind, 0)
        return ru.SHOWCASE_PHOTOS.format(n=n) if n else ru.SHOWCASE_EMPTY

    return ru.SHOWCASE.format(
        place=label("place"),
        directions=label("directions"),
        work=label("work"),
        about=ru.SHOWCASE_FILLED if master.about else ru.SHOWCASE_EMPTY,
    )


@router.message(Command("showcase"))
async def cmd_showcase(message: Message, session: AsyncSession) -> None:
    master = await _master(message, session)
    if master is None:
        return
    await message.answer(
        await _showcase_text(session, master), reply_markup=kb.showcase()
    )


@router.callback_query(F.data == "showcase")
async def open_showcase(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return
    await state.clear()
    await call.message.edit_text(
        await _showcase_text(session, master), reply_markup=kb.showcase()
    )
    await call.answer()


@router.callback_query(F.data.startswith("ph:"))
async def open_section(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    kind = call.data.split(":")[1]

    if kind == "about":
        await state.set_state(Showcase.about)
        await call.message.answer(ru.ASK_ABOUT)
        await call.answer()
        return

    if kind not in PROMPTS:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    existing = await repo.photos_of(session, master.id, kind)
    limit = repo.PHOTO_LIMITS[kind]

    # Показываем, что уже загружено — иначе непонятно, что там лежит.
    for photo in existing:
        await call.message.answer_photo(photo.tg_file_id)

    await state.set_state(Showcase.photos)
    await state.update_data(kind=kind)
    await call.message.answer(
        PROMPTS[kind].format(limit=limit),
        reply_markup=kb.photo_section(kind, has_photos=bool(existing)),
    )
    await call.answer()


@router.message(Showcase.photos, F.photo)
async def save_photo(message: Message, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(message, session)
    if master is None:
        await state.clear()
        return

    data = await state.get_data()
    kind = data["kind"]
    limit = repo.PHOTO_LIMITS[kind]

    # Берём самый крупный размер: Telegram присылает несколько.
    file_id = message.photo[-1].file_id
    photo = await repo.add_photo(
        session, master_id=master.id, kind=kind, tg_file_id=file_id
    )
    if photo is None:
        await message.answer(ru.PHOTO_LIMIT.format(limit=limit))
        return

    total = len(await repo.photos_of(session, master.id, kind))
    await message.answer(ru.PHOTO_ADDED.format(n=total, limit=limit))
    log.info("photo_added", master_id=master.id, kind=kind, total=total)


@router.message(Showcase.photos, Command("done"))
async def finish_photos(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(message, session)
    await state.clear()
    if master is None:
        return
    await message.answer(ru.PHOTOS_DONE)
    await message.answer(
        await _showcase_text(session, master), reply_markup=kb.showcase()
    )


@router.message(Showcase.photos)
async def expect_photo(message: Message) -> None:
    await message.answer(ru.PHOTO_NEED_PHOTO)


@router.callback_query(F.data.startswith("phdel:"))
async def clear_section(
    call: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    master = await _master(call, session)
    if master is None:
        await call.answer(ru.ERR_EXPIRED, show_alert=True)
        return

    kind = call.data.split(":")[1]
    removed = await repo.clear_photos(session, master.id, kind)
    await state.clear()

    await call.answer(ru.PHOTOS_CLEARED)
    await call.message.answer(
        await _showcase_text(session, master), reply_markup=kb.showcase()
    )
    log.info("photos_cleared", master_id=master.id, kind=kind, removed=removed)


@router.message(Showcase.about, F.text)
async def save_about(message: Message, session: AsyncSession, state: FSMContext) -> None:
    master = await _master(message, session)
    await state.clear()
    if master is None:
        return

    raw = message.text.strip()
    master.about = None if raw in {"-", "—"} else raw[:1000]
    await session.flush()

    await message.answer(ru.ABOUT_SAVED)
    await message.answer(
        await _showcase_text(session, master), reply_markup=kb.showcase()
    )
    log.info("about_updated", master_id=master.id)
