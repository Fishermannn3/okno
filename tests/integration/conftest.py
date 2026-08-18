import os

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings

#: Отдельная тестовая база, если задана; иначе рабочая из .env.
DSN = os.getenv("TEST_DATABASE_URL") or settings.database_url


@pytest_asyncio.fixture
async def session():
    """Сессия в незакоммиченной транзакции: после теста база остаётся чистой."""
    if not DSN:
        pytest.skip("DATABASE_URL не задан")

    engine = create_async_engine(DSN)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except (OperationalError, DBAPIError) as exc:
        await engine.dispose()
        pytest.skip(f"база недоступна: {type(exc).__name__}")

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        try:
            yield db
        finally:
            await db.rollback()
    await engine.dispose()
