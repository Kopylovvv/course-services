"""Жизненный цикл приложения."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import cast

from fastapi import FastAPI
from httpx2 import AsyncClient

from src.application.checks import Dispatcher
from src.application.ports import UnitOfWork
from src.core.checker import Checker
from src.core.config import Settings
from src.db.database import SqlDatabase
from src.infrastructure.memory import MemoryDatabase

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan_service_router(_app: FastAPI) -> AsyncIterator[None]:
    """Управлять жизненным циклом служебного роутера."""
    logger.debug("Lifespan (service router) startup")
    yield
    logger.debug("Lifespan (service router) shutdown")


@asynccontextmanager
async def open_database(settings: Settings) -> AsyncIterator[UnitOfWork]:
    """Подключить хранилище и заполнить справочник пользователей."""
    if not settings.database_url:
        yield MemoryDatabase(settings.users)
        return
    db = SqlDatabase(settings.database_url)
    try:
        await db.seed(settings.users)
        yield db
    finally:
        await db.close()


@asynccontextmanager
async def lifespan_app(app: FastAPI) -> AsyncIterator[None]:
    """Управлять жизненным циклом приложения."""
    logger.debug("Lifespan (app) startup")
    settings = cast(Settings, app.state.settings)
    async with (
        open_database(settings) as db,
        AsyncClient(
            transport=app.state.checker_transport,
            timeout=None,
            trust_env=False,
        ) as client,
    ):
        app.state.db = db
        checker = Checker(client, settings.checker)
        dispatcher = Dispatcher(db, checker, settings.checker.lease)
        app.state.dispatcher = dispatcher
        worker = asyncio.create_task(dispatcher.run(settings.checker.poll_interval))
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
    logger.debug("Lifespan (app) shutdown")
