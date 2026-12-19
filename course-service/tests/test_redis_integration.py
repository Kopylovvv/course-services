"""реальный Redis для кеширования и ограничения частоты запросов"""

import pytest
from fastapi.testclient import TestClient
from httpx import MockTransport, Response
from testcontainers.redis import RedisContainer

from src.core.config import RateLimitSettings
from tests.test_api import ADMIN, BASE, OTHER_STUDENT, STUDENT, auth, course, make_app

pytestmark = [pytest.mark.integration, pytest.mark.containers]


@pytest.fixture(scope="module")
def redis_url():
    with RedisContainer("redis:8-alpine") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(6379)
        yield f"redis://{host}:{port}/0"


def app_with_cache(redis_url):
    app = make_app(MockTransport(lambda _: Response(200, json={})))
    app.state.settings.redis_url = redis_url
    return app


def test_catalog_compares_off_and_on_and_invalidates(redis_url):
    app = app_with_cache(redis_url)
    app.state.settings.cache.ttl = 0
    path = f"{BASE}/courses"
    admin = auth("admin", ADMIN)
    with TestClient(app) as api:
        course_id = course(api)
        without_cache = api.get(path, headers=admin)
        assert without_cache.headers["X-Cache"] == "BYPASS"
        app.state.settings.cache.ttl = 60

        first = api.get(path, headers=admin)
        second = api.get(path, headers=admin)
        assert first.json() == second.json() == without_cache.json()
        assert (first.headers["X-Cache"], second.headers["X-Cache"]) == ("MISS", "HIT")

        student = api.get(path, headers=auth("student", STUDENT))
        assert student.headers["X-Cache"] == "BYPASS"
        assert student.json()["data"] == []

        reply = api.patch(
            f"{path}/{course_id}",
            headers=admin,
            json={"title": "Обновлённый учебный курс"},
        )
        assert reply.status_code == 200
        after_patch = api.get(path, headers=admin)
        assert after_patch.headers["X-Cache"] == "MISS"
        assert after_patch.json()["data"][0]["title"] == "Обновлённый учебный курс"


def test_rate_limited_user_has_separate_window(redis_url):
    app = app_with_cache(redis_url.rsplit("/", 1)[0] + "/1")
    app.state.settings.rate_limit = RateLimitSettings(requests=2, window=60)
    path = f"{BASE}/courses"
    with TestClient(app) as api:
        actor = auth("student", OTHER_STUDENT)
        for _ in range(2):
            assert api.get(path, headers=actor).status_code == 200
        blocked = api.get(path, headers=actor)
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert 1 <= int(blocked.headers["Retry-After"]) <= 60

        assert api.get(path, headers=auth("student", STUDENT)).status_code == 200
