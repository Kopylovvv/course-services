"""Фикстуры для проверки веб-приложения."""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.config import Settings, get_settings
from src.web.app import create_app
from src.web.lifespans import lifespan_app
from src.web.routers import service_router


@pytest.fixture(autouse=True)
def isolate_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Не открывать пользовательскую БД, даже если она задана в .env."""
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    """Получить настройки приложения."""
    return get_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    """Создать приложение для теста."""
    return create_app(settings, (service_router,), lifespan=lifespan_app)


@pytest.fixture
def app_client(app: FastAPI) -> Iterator[TestClient]:
    """Запустить жизненный цикл и предоставить тестовый клиент."""
    with TestClient(app) as client:
        yield client
