"""политика кеша, лимит запросов и повторы Celery без сети"""

import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from generated.models import CoursesPage, Pagination
from src import background
from src.application.queries import CoursesQuery
from src.core.config import CacheSettings, RateLimitSettings, Settings
from src.infrastructure.redis_state import CATALOG_REVISION, RedisState

pytestmark = pytest.mark.unit


@pytest.fixture
def cache_redis():
    client = AsyncMock(spec=Redis)
    storage: dict[str, bytes] = {}
    client.get = AsyncMock(side_effect=storage.get)

    async def set_value(key, value, *, nx=False, ex=None):
        if not nx or key not in storage:
            storage[key] = value.encode()
            return True
        return None

    client.set = AsyncMock(side_effect=set_value)
    return client, storage


def empty_page(limit=10):
    return CoursesPage(data=[], pagination=Pagination(limit=limit, offset=0, total=0))


@pytest.mark.asyncio
async def test_catalog_hit_and_query_isolation(cache_redis):
    client, storage = cache_redis
    cache = RedisState(client, CacheSettings(ttl=12), RateLimitSettings())
    load = AsyncMock(return_value=empty_page())
    query = CoursesQuery()

    assert await cache.catalog(query, load) == (empty_page(), "MISS")
    assert await cache.catalog(query, load) == (empty_page(), "HIT")
    load.assert_awaited_once()
    versioned_key = next(key for key in storage if key != CATALOG_REVISION)
    client.set.assert_awaited_with(versioned_key, empty_page().model_dump_json(), ex=12)

    load.return_value = empty_page(2)
    assert await cache.catalog(CoursesQuery(limit=2), load) == (empty_page(2), "MISS")


@pytest.mark.asyncio
async def test_late_catalog_read_cannot_restore_old_cache(cache_redis):
    client, _ = cache_redis
    cache = RedisState(client, CacheSettings(), RateLimitSettings())
    started, finished = asyncio.Event(), asyncio.Event()
    query = CoursesQuery()

    async def stale_read():
        started.set()
        await finished.wait()
        return empty_page()

    stale = asyncio.create_task(cache.catalog(query, stale_read))
    await started.wait()
    await cache.invalidate_catalog()
    finished.set()
    await stale

    fresh = AsyncMock(return_value=empty_page(2))
    assert await cache.catalog(query, fresh) == (empty_page(2), "MISS")
    assert await cache.catalog(query, fresh) == (empty_page(2), "HIT")
    fresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_catalog_bypasses_disabled_cache(cache_redis):
    client, _ = cache_redis
    cache = RedisState(client, CacheSettings(ttl=0), RateLimitSettings())
    assert await cache.catalog(
        CoursesQuery(), AsyncMock(return_value=empty_page())
    ) == (
        empty_page(),
        "BYPASS",
    )
    await cache.invalidate_catalog()
    client.get.assert_not_awaited()
    client.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_outage_does_not_prevent_database_read_or_limit_fallback(cache_redis):
    client, _ = cache_redis
    client.get.side_effect = RedisConnectionError()
    client.execute_command.side_effect = RedisConnectionError()
    cache = RedisState(client, CacheSettings(), RateLimitSettings())
    assert await cache.catalog(
        CoursesQuery(), AsyncMock(return_value=empty_page())
    ) == (
        empty_page(),
        "BYPASS",
    )
    assert await cache.retry_after(uuid4()) is None


@pytest.mark.asyncio
async def test_invalid_redis_value_is_replaced(cache_redis):
    client, storage = cache_redis
    cache = RedisState(client, CacheSettings(), RateLimitSettings())
    query = CoursesQuery()
    load = AsyncMock(return_value=empty_page())
    await cache.catalog(query, load)
    key = next(key for key in storage if key != CATALOG_REVISION)
    storage[key] = b"not json"

    assert await cache.catalog(query, load) == (empty_page(), "MISS")
    assert await cache.catalog(query, load) == (empty_page(), "HIT")
    assert load.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "count,ttl,expected", [(2, 1200, None), (3, 1200, 2), (4, 1, 1)]
)
async def test_limit_boundary_and_retry_after(cache_redis, count, ttl, expected):
    client, _ = cache_redis
    client.execute_command.return_value = (count, ttl)
    cache = RedisState(client, CacheSettings(), RateLimitSettings(requests=2, window=3))
    principal = uuid4()
    assert await cache.retry_after(principal) == expected
    command, _, count_keys, key, window = client.execute_command.await_args.args
    assert (command, count_keys, key, window) == (
        "EVAL",
        1,
        f"course-service:rate:{principal}",
        3000,
    )


@pytest.mark.asyncio
async def test_limit_can_be_disabled(cache_redis):
    client, _ = cache_redis
    cache = RedisState(client, CacheSettings(), RateLimitSettings(requests=0))
    assert await cache.retry_after(uuid4()) is None
    client.execute_command.assert_not_awaited()


@pytest.mark.parametrize("failures,success,attempts", [(1, True, 2), (4, False, 4)])
def test_celery_retries_transient_errors_only_up_to_limit(
    monkeypatch, failures, success, attempts
):
    processing = Mock(side_effect=[OSError("temporary")] * failures + [None])
    monkeypatch.setattr(
        background, "active_worker", Mock(return_value=Mock(process=processing))
    )

    result = background.process_outbox.apply(throw=False)

    assert result.successful() is success
    assert processing.call_count == attempts


@pytest.mark.parametrize(
    "database,broker,distributed",
    [
        ("", "", False),
        ("", "memory://", False),
        ("sqlite+aiosqlite:///demo", "", False),
        ("sqlite+aiosqlite:///demo", "memory://", True),
    ],
)
def test_distributed_worker_requires_database_and_broker(database, broker, distributed):
    config = Settings(
        database_url=database, celery={"broker_url": broker}, _env_file=None
    )
    assert config.distributed_checks is distributed
