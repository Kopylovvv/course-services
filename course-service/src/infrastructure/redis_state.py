"""кеш каталога и счётчик запросов в Redis"""

import logging
from collections.abc import Awaitable, Callable
from hashlib import sha256
from math import ceil
from typing import Literal, cast
from uuid import UUID, uuid4

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from generated.models import CoursesPage
from src.application.queries import CoursesQuery
from src.core.config import CacheSettings, RateLimitSettings

logger = logging.getLogger(__name__)

CATALOG_REVISION = "course-service:catalog:revision"
type CacheStatus = Literal["HIT", "MISS", "BYPASS"]

RATE_WINDOW = """
local count = redis.call("INCR", KEYS[1])
local ttl = redis.call("PTTL", KEYS[1])
if ttl < 0 then
    redis.call("PEXPIRE", KEYS[1], ARGV[1])
    ttl = tonumber(ARGV[1])
end
return {count, ttl}
"""


class RedisState:
    """чтение каталога через кеш и лимит на владельца проверенного токена"""

    def __init__(
        self, client: Redis, cache: CacheSettings, limit: RateLimitSettings
    ) -> None:
        self.client = client
        self.cache = cache
        self.limit = limit

    async def catalog(
        self, query: CoursesQuery, load: Callable[[], Awaitable[CoursesPage]]
    ) -> tuple[CoursesPage, CacheStatus]:
        """читать общий каталог администратора с учётом параметров списка"""
        if not self.cache.ttl:
            return await load(), "BYPASS"
        try:
            revision = await self.client.get(CATALOG_REVISION)
            if revision is None:
                await self.client.set(CATALOG_REVISION, uuid4().hex, nx=True)
                revision = await self.client.get(CATALOG_REVISION)
            if revision is None:
                return await load(), "BYPASS"
            query_hash = sha256(query.model_dump_json().encode()).hexdigest()
            key = f"course-service:catalog:{revision.decode()}:{query_hash}"
            value = await self.client.get(key)
        except RedisError as exc:
            logger.warning("Каталог Redis недоступен: %s", type(exc).__name__)
            return await load(), "BYPASS"

        if value is not None:
            try:
                return CoursesPage.model_validate_json(value), "HIT"
            except ValidationError:
                logger.warning("Страница каталога в Redis не соответствует схеме")

        result = await load()
        try:
            await self.client.set(key, result.model_dump_json(), ex=self.cache.ttl)
        except RedisError as exc:
            logger.warning("Кеш каталога не записан: %s", type(exc).__name__)
            return result, "BYPASS"
        return result, "MISS"

    async def invalidate_catalog(self) -> None:
        if self.cache.ttl:
            try:
                # чтение, начатое до изменения, запишет страницу в прежнюю версию
                await self.client.set(CATALOG_REVISION, uuid4().hex)
            except RedisError as exc:
                logger.warning("Кеш каталога не сброшен: %s", type(exc).__name__)

    async def retry_after(self, actor_id: UUID) -> int | None:
        """вернуть число секунд до конца окна, если лимит превышен"""
        if not self.limit.requests:
            return None
        execute = cast(
            Callable[[str, str, int, str, int], Awaitable[tuple[int, int]]],
            self.client.execute_command,
        )
        try:
            count, ttl = await execute(
                "EVAL",
                RATE_WINDOW,
                1,
                f"course-service:rate:{actor_id}",
                self.limit.window * 1000,
            )
        except RedisError as exc:
            logger.warning("Счётчик запросов Redis недоступен: %s", type(exc).__name__)
            return None
        return max(1, ceil(ttl / 1000)) if count > self.limit.requests else None
