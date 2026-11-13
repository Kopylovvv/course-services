"""Создание веб-приложения."""

from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, FastAPI
from httpx2 import AsyncBaseTransport

from src.core.config import Settings
from src.infrastructure.memory import MemoryDatabase
from src.web.api import add_error_handlers, correlate


def create_app(
    settings: Settings,
    routers: Iterable[APIRouter],
    *,
    checker_transport: AsyncBaseTransport | None = None,
    **params: Any,
) -> FastAPI:
    """Создать приложение и подключить роутеры."""
    app_params = {**settings.app.model_dump(), **params}
    app = FastAPI(generate_unique_id_function=lambda route: route.name, **app_params)
    app.state.settings = settings
    app.state.db = MemoryDatabase(settings.users)
    app.state.checker_transport = checker_transport
    app.middleware("http")(correlate)
    add_error_handlers(app)
    for router in routers:
        app.include_router(router)
    return app
