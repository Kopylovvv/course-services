"""Жизненный цикл приложения."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import cast

from fastapi import FastAPI
from httpx2 import AsyncClient

from src.application.checks import Dispatcher
from src.core.checker import Checker
from src.core.config import Settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan_service_router(_app: FastAPI) -> AsyncIterator[None]:
    """Управлять жизненным циклом служебного роутера."""
    logger.debug("Lifespan (service router) startup")
    yield
    logger.debug("Lifespan (service router) shutdown")


@asynccontextmanager
async def lifespan_app(app: FastAPI) -> AsyncIterator[None]:
    """Управлять жизненным циклом приложения."""
    logger.debug("Lifespan (app) startup")
    settings = cast(Settings, app.state.settings)
    async with AsyncClient(
        transport=app.state.checker_transport,
        timeout=None,
        trust_env=False,
    ) as client:
        checker = Checker(client, settings.checker)
        dispatcher = Dispatcher(app.state.db, checker, settings.checker.lease)
        app.state.dispatcher = dispatcher
        worker = asyncio.create_task(dispatcher.run(settings.checker.poll_interval))
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
    logger.debug("Lifespan (app) shutdown")
