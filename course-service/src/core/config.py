"""настройки сервиса"""

import functools
from typing import Literal, final
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

type Role = Literal["admin", "professor", "student"]


class AppSettings(BaseSettings):
    """настройки веб-приложения"""

    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"
    version: str = "0.1.0"
    debug: bool = False


class AuthSettings(BaseModel):
    """параметры проверки токена"""

    secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    issuer: str = "course-service"
    audience: str = "course-service"


class CheckerSettings(BaseModel):
    """адрес, таймаут и лимит запросов к проверяющему сервису"""

    url: HttpUrl = HttpUrl("http://127.0.0.1:8889/checks")
    timeout: float = Field(default=2.0, gt=0)
    concurrency: int = Field(default=2, ge=1)
    lease: float = Field(default=60, gt=0)
    poll_interval: float = Field(default=5, gt=0)
    retries: int = Field(default=2, ge=0, le=5)
    backoff: float = Field(default=0.1, ge=0)
    failure_threshold: int = Field(default=3, ge=1)
    reset_timeout: float = Field(default=30.0, gt=0)


class CacheSettings(BaseModel):
    """срок жизни страницы каталога в секундах, ноль отключает кеш"""

    ttl: int = Field(default=60, ge=0)


class RateLimitSettings(BaseModel):
    """количество запросов пользователя за одно окно"""

    requests: int = Field(default=60, ge=0)
    window: int = Field(default=60, gt=0)


class CelerySettings(BaseModel):
    """адрес отдельного брокера фоновых задач"""

    broker_url: str = ""


class WebhookSettings(BaseModel):
    """ключ подписи и допустимое расхождение времени в секундах"""

    secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    tolerance: int = Field(default=300, ge=0)


class UserSettings(BaseModel):
    """запись из справочника пользователей"""

    role: Role
    full_name: str = Field(min_length=1, max_length=255)


@final
class Settings(BaseSettings):
    """общие настройки сервиса"""

    app: AppSettings = Field(default_factory=AppSettings)
    database_url: str = ""
    redis_url: str = ""
    cache: CacheSettings = Field(default_factory=CacheSettings)
    rate_limit: RateLimitSettings = Field(default_factory=RateLimitSettings)
    celery: CelerySettings = Field(default_factory=CelerySettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    checker: CheckerSettings = Field(default_factory=CheckerSettings)
    webhook: WebhookSettings = Field(default_factory=WebhookSettings)
    users: dict[UUID, UserSettings] = Field(default_factory=dict)
    timezone: ZoneInfo = Field(default_factory=lambda: ZoneInfo("Europe/Moscow"))

    @property
    def distributed_checks(self) -> bool:
        # pylint: disable-next=no-member
        return bool(self.database_url and self.celery.broker_url)

    model_config = SettingsConfigDict(
        extra="allow",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings() -> Settings:
    return Settings()
