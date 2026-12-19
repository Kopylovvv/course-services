"""создание веб-приложения"""

from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, FastAPI
from httpx import AsyncBaseTransport

from src.core.config import Settings
from src.web.api import add_error_handlers, correlate


def create_app(
    settings: Settings,
    routers: Iterable[APIRouter],
    *,
    checker_transport: AsyncBaseTransport | None = None,
    **params: Any,
) -> FastAPI:
    """создать приложение и подключить роутеры"""
    app_params = {**settings.app.model_dump(), **params}
    app = FastAPI(generate_unique_id_function=lambda route: route.name, **app_params)
    app.state.settings = settings
    app.state.checker_transport = checker_transport
    app.state.redis_state = None
    app.middleware("http")(correlate)
    add_error_handlers(app)
    for router in routers:
        app.include_router(router)
    return app
