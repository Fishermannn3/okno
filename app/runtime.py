"""Платформенные особенности запуска.

Windows по умолчанию поднимает ProactorEventLoop, а psycopg3 в асинхронном
режиме на нём не работает вовсе. Переключаем на селекторный цикл — иначе
любое обращение к базе падает с InterfaceError ещё до первого запроса.
"""

import asyncio
import sys
import warnings


def configure_event_loop() -> None:
    if sys.platform != "win32":
        return
    with warnings.catch_warnings():
        # В 3.14 политики циклов объявлены устаревшими, но замены,
        # действующей на uvicorn и alembic сразу, пока нет.
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
