from contextlib import asynccontextmanager

from aiogram.types import Update
from fastapi import FastAPI, Header, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import __version__
from app.bot.dispatcher import build_bot, build_dispatcher
from app.config import settings
from app.db.session import SessionFactory, dispose_engine
from app.logging_setup import get_logger, setup_logging
from app.runtime import configure_event_loop

log = get_logger(__name__)

configure_event_loop()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    app.state.bot = None
    app.state.dp = None

    if settings.bot_configured:
        app.state.bot = build_bot()
        app.state.dp = await build_dispatcher()
        if settings.webhook_url:
            await app.state.bot.set_webhook(
                settings.webhook_url,
                secret_token=settings.webhook_secret or None,
                drop_pending_updates=True,
                allowed_updates=app.state.dp.resolve_used_update_types(),
            )
            log.info("webhook_set", url=settings.webhook_url)
        else:
            log.warning("webhook_not_set", reason="WEBHOOK_BASE_URL пуст")
    else:
        log.warning("bot_not_configured", reason="BOT_TOKEN пуст")

    yield

    if app.state.bot is not None:
        await app.state.bot.session.close()
    await dispose_engine()


app = FastAPI(
    title="Окно Мастера",
    version=__version__,
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url=None,
)


@app.get("/healthz")
async def healthz() -> Response:
    db_ok = True
    db_error: str | None = None
    try:
        async with SessionFactory() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 — проверка здоровья обязана отвечать всегда
        db_ok = False
        db_error = type(exc).__name__

    body = {
        "status": "ok" if db_ok else "degraded",
        "version": __version__,
        "db": "ok" if db_ok else db_error,
        "bot": "configured" if settings.bot_configured else "not_configured",
    }
    code = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(body, status_code=code)


@app.post(settings.webhook_path, include_in_schema=False)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> Response:
    if settings.webhook_secret and x_telegram_bot_api_secret_token != settings.webhook_secret:
        log.warning("webhook_bad_secret")
        return Response(status_code=status.HTTP_403_FORBIDDEN)

    bot, dp = request.app.state.bot, request.app.state.dp
    if bot is None or dp is None:
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    update = Update.model_validate(await request.json(), context={"bot": bot})
    try:
        await dp.feed_update(bot, update)
    except Exception:
        # 5xx заставит Telegram повторять апдейт по кругу — отвечаем 200 и чиним по логам.
        log.exception("update_failed", update_id=update.update_id)

    return Response(status_code=status.HTTP_200_OK)
