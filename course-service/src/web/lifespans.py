"""жизненный цикл приложения"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import cast

from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis

from src.application.checks import Dispatcher
from src.application.ports import UnitOfWork
from src.core.checker import Checker
from src.core.config import Settings
from src.db.database import SqlDatabase
from src.infrastructure.memory import MemoryDatabase
from src.infrastructure.redis_state import RedisState

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan_service_router(_app: FastAPI) -> AsyncIterator[None]:
    logger.debug("Lifespan (service router) startup")
    yield
    logger.debug("Lifespan (service router) shutdown")


@asynccontextmanager
async def open_database(settings: Settings) -> AsyncIterator[UnitOfWork]:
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
async def open_redis(settings: Settings) -> AsyncIterator[RedisState | None]:
    if not settings.redis_url:
        yield None
        return
    async with Redis.from_url(
        settings.redis_url, socket_connect_timeout=0.3, socket_timeout=0.3
    ) as client:
        yield RedisState(client, settings.cache, settings.rate_limit)


@asynccontextmanager
async def lifespan_app(app: FastAPI) -> AsyncIterator[None]:
    """управлять жизненным циклом приложения"""
    logger.debug("Lifespan (app) startup")
    settings = cast(Settings, app.state.settings)
    async with (
        open_database(settings) as db,
        open_redis(settings) as redis_state,
        AsyncClient(
            transport=app.state.checker_transport,
            timeout=None,
            trust_env=False,
        ) as client,
    ):
        app.state.db = db
        app.state.redis_state = redis_state
        checker = Checker(client, settings.checker)
        dispatcher = Dispatcher(db, checker, settings.checker.lease)
        app.state.dispatcher = dispatcher
        if settings.distributed_checks:
            yield
        else:
            worker = asyncio.create_task(dispatcher.run(settings.checker.poll_interval))
            try:
                yield
            finally:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
    logger.debug("Lifespan (app) shutdown")
