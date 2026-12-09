"""Настройки сервиса."""

import functools
from typing import Literal, final
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

type Role = Literal["admin", "professor", "student"]


class AppSettings(BaseSettings):
    """Настройки веб-приложения."""

    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"
    version: str = "0.1.0"
    debug: bool = False


class AuthSettings(BaseModel):
    """Параметры проверки токена."""

    secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    issuer: str = "course-service"
    audience: str = "course-service"


class CheckerSettings(BaseModel):
    """Адрес, таймаут и лимит запросов к проверяющему сервису."""

    url: HttpUrl = HttpUrl("http://127.0.0.1:8889/checks")
    timeout: float = Field(default=2.0, gt=0)
    concurrency: int = Field(default=2, ge=1)
    lease: float = Field(default=60, gt=0)
    poll_interval: float = Field(default=5, gt=0)
    retries: int = Field(default=2, ge=0, le=5)
    backoff: float = Field(default=0.1, ge=0)
    failure_threshold: int = Field(default=3, ge=1)
    reset_timeout: float = Field(default=30.0, gt=0)


class WebhookSettings(BaseModel):
    """Ключ подписи и допустимое расхождение времени в секундах."""

    secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    tolerance: int = Field(default=300, ge=0)


class UserSettings(BaseModel):
    """Запись из справочника пользователей."""

    role: Role
    full_name: str = Field(min_length=1, max_length=255)


@final
class Settings(BaseSettings):
    """Общие настройки сервиса."""

    app: AppSettings = Field(default_factory=AppSettings)
    database_url: str = ""
    auth: AuthSettings = Field(default_factory=AuthSettings)
    checker: CheckerSettings = Field(default_factory=CheckerSettings)
    webhook: WebhookSettings = Field(default_factory=WebhookSettings)
    users: dict[UUID, UserSettings] = Field(default_factory=dict)
    timezone: ZoneInfo = Field(default_factory=lambda: ZoneInfo("Europe/Moscow"))

    model_config = SettingsConfigDict(
        extra="allow",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings() -> Settings:
    """Загрузить и кешировать настройки."""
    return Settings()
