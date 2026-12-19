"""проверки API курсов и обработки сдач"""

import asyncio
import json
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
import yaml
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient, MockTransport, Request, Response
from pydantic import SecretStr

from src.core.checker import Checker
from src.core.config import (
    AppSettings,
    AuthSettings,
    CheckerSettings,
    Role,
    Settings,
    UserSettings,
    get_settings,
)
from src.web.app import create_app
from src.web.assignments import router as assignments
from src.web.courses import router as courses
from src.web.lifespans import lifespan_app
from src.web.submissions import router as submissions

pytestmark = pytest.mark.integration

SECRET = "course-service-test-signing-key-with-32-bytes"
ADMIN, TEACHER, OTHER_TEACHER, STUDENT, OTHER_STUDENT = [uuid4() for _ in range(5)]
REPO = "https://example.org/repository"
ARTIFACT = "https://example.org/results/report.zip"
REVIEW = {"feedback": "Работа принята", "mark": 8.5, "status": "PASSED"}
BASE = "/api/v1"


@pytest.fixture(params=["memory", "sqlite"], autouse=True)
def api_storage(request, tmp_path, monkeypatch, isolate_database):
    if request.param == "sqlite":
        monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'api.db'}")
        get_settings.cache_clear()
        command.upgrade(Config("alembic.ini"), "head")
    yield


def token(role: Role, user: UUID, **claims: object) -> str:
    return jwt.encode(
        {
            "sub": str(user),
            "role": role,
            "iss": "course-service",
            "aud": "course-service",
            "exp": int(time.time()) + 120,
            **claims,
        },
        SECRET,
        algorithm="HS256",
    )


def auth(role: Role, user: UUID, *, key: UUID | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token(role, user)}"}
    if key is not None:
        headers["Idempotency-Key"] = str(key)
    return headers


def make_app(
    transport: MockTransport, *, slots: int = 2, timeout: float = 1
) -> FastAPI:
    settings = Settings(
        app=AppSettings(),
        auth=AuthSettings(secret=SecretStr(SECRET)),
        checker=CheckerSettings(concurrency=slots, timeout=timeout, retries=0),
        users={
            TEACHER: UserSettings(role="professor", full_name="Преподаватель"),
            OTHER_TEACHER: UserSettings(
                role="professor", full_name="Другой преподаватель"
            ),
            STUDENT: UserSettings(role="student", full_name="Студент"),
            OTHER_STUDENT: UserSettings(role="student", full_name="Другой студент"),
        },
    )
    return create_app(
        settings,
        (courses, assignments, submissions),
        checker_transport=transport,
        lifespan=lifespan_app,
    )


@pytest.fixture
def client() -> Iterator[TestClient]:
    def check(_request: Request) -> Response:
        return Response(200, json={"review": REVIEW, "artifacts_url": ARTIFACT})

    with TestClient(make_app(MockTransport(check))) as api:
        yield api


def error(response: Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    detail = response.json()["error"]
    assert detail["status"] == status
    assert detail["code"] == code
    assert detail["path"] == response.request.url.path
    assert str(UUID(response.headers["X-Request-ID"])) == detail["request_id"]


def course_payload(**fields: object) -> dict[str, object]:
    return {
        "title": "Разработка серверного приложения",
        "description": "Практика проектирования и реализации учебного API.",
        "teacher_id": str(TEACHER),
        "status": "ACTIVE",
        **fields,
    }


def course(client: TestClient, **fields: object) -> str:
    response = client.post(
        f"{BASE}/courses",
        json=course_payload(**fields),
        headers=auth("admin", ADMIN, key=uuid4()),
    )
    assert response.status_code == 201, response.text
    assert response.headers["Location"] == f"{BASE}/courses/{response.json()['id']}"
    return str(response.json()["id"])


def enroll(client: TestClient, course_id: str, student: UUID = STUDENT) -> None:
    response = client.post(
        f"{BASE}/courses/{course_id}/students/{student}",
        headers=auth("admin", ADMIN, key=uuid4()),
    )
    assert response.status_code == 201, response.text


def assignment_payload(
    app: FastAPI, course_id: str, **fields: object
) -> dict[str, object]:
    today = datetime.now(app.state.settings.timezone).date()
    return {
        "course_id": course_id,
        "title": "Реализовать API",
        "description": "Проверка обработки запросов",
        "date_start": today.isoformat(),
        "date_end": today.isoformat(),
        **fields,
    }


def assignment(client: TestClient, course_id: str, **fields: object) -> str:
    response = client.post(
        f"{BASE}/assignments",
        json=assignment_payload(client.app, course_id, **fields),
        headers=auth("professor", TEACHER, key=uuid4()),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def submit(
    client: TestClient, assignment_id: str, *, key: UUID | None = None
) -> Response:
    return client.post(
        f"{BASE}/submissions",
        json={"assignment_id": assignment_id, "repository_url": REPO},
        headers=auth("student", STUDENT, key=key or uuid4()),
    )


def close_assignment(client: TestClient, assignment_id: str) -> None:
    yesterday = datetime.now(client.app.state.settings.timezone).date() - timedelta(
        days=1
    )
    response = client.patch(
        f"{BASE}/assignments/{assignment_id}",
        json={"date_start": yesterday.isoformat(), "date_end": yesterday.isoformat()},
        headers=auth("professor", TEACHER),
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "authorization,code",
    [
        (None, "TOKEN_MISSING"),
        ("Basic example", "TOKEN_INVALID"),
        ("Bearer bad.token.value", "TOKEN_INVALID"),
        (f"Bearer {token('admin', ADMIN, exp=1)}", "TOKEN_EXPIRED"),
        (f"Bearer {token('admin', ADMIN, aud='wrong')}", "TOKEN_INVALID"),
        (f"Bearer {token('admin', ADMIN, iss='wrong')}", "TOKEN_INVALID"),
        (f"Bearer {token('admin', ADMIN, sub='not-a-uuid')}", "TOKEN_INVALID"),
    ],
)
def test_auth(client: TestClient, authorization: str | None, code: str) -> None:
    correlation = str(uuid4())
    headers = {"X-Request-ID": correlation}
    if authorization is not None:
        headers["Authorization"] = authorization
    response = client.get(f"{BASE}/courses", headers=headers)
    error(response, 401, code)
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.headers["X-Request-ID"] == correlation


def test_course_operations(client: TestClient) -> None:
    endpoint = f"{BASE}/courses"
    admin = auth("admin", ADMIN)
    teacher = auth("professor", TEACHER)
    key_headers = auth("admin", ADMIN, key=uuid4())
    error(
        client.post(endpoint, json=course_payload(), headers=admin),
        422,
        "VALIDATION_ERROR",
    )
    error(
        client.post(
            endpoint,
            json=course_payload(),
            headers=auth("professor", TEACHER, key=uuid4()),
        ),
        403,
        "ACCESS_DENIED",
    )
    error(
        client.post(
            endpoint, json=course_payload(teacher_id=str(uuid4())), headers=key_headers
        ),
        404,
        "USER_NOT_FOUND",
    )
    first = client.post(endpoint, json=course_payload(), headers=key_headers)
    assert first.status_code == 201
    assert (
        client.post(endpoint, json=course_payload(), headers=key_headers).json()
        == first.json()
    )
    error(
        client.post(
            endpoint, json=course_payload(status="CLOSED"), headers=key_headers
        ),
        409,
        "IDEMPOTENCY_KEY_CONFLICT",
    )
    course_id = first.json()["id"]
    item = f"{endpoint}/{course_id}"
    assert client.get(item, headers=teacher).json() == first.json()
    error(
        client.get(item, headers=auth("professor", OTHER_TEACHER)), 403, "ACCESS_DENIED"
    )
    error(client.patch(item, json={}, headers=teacher), 422, "VALIDATION_ERROR")
    error(
        client.patch(item, json={"title": None}, headers=teacher),
        422,
        "VALIDATION_ERROR",
    )
    error(
        client.patch(item, json={"teacher_id": str(OTHER_TEACHER)}, headers=teacher),
        403,
        "ACCESS_DENIED",
    )
    assert (
        client.patch(item, json={"status": "CLOSED"}, headers=teacher).json()["status"]
        == "CLOSED"
    )
    course(client)
    result = client.get(
        endpoint, params={"status": "ACTIVE", "limit": 1, "offset": 1}, headers=admin
    )
    assert result.json() == {
        "data": [],
        "pagination": {"limit": 1, "offset": 1, "total": 1},
    }
    error(
        client.get(endpoint, params={"limit": 101}, headers=admin),
        422,
        "VALIDATION_ERROR",
    )
    deleted = client.delete(item, headers=admin)
    assert deleted.status_code == 204 and not deleted.content
    error(client.get(item, headers=admin), 404, "COURSE_NOT_FOUND")


def test_idempotency_key_expires(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = datetime.now().astimezone()
    monkeypatch.setattr("src.application.rules.now", lambda: clock)
    headers = auth("admin", ADMIN, key=uuid4())
    path = f"{BASE}/courses"
    first = client.post(path, headers=headers, json=course_payload())
    clock += timedelta(seconds=86399)
    assert (
        client.post(path, headers=headers, json=course_payload()).json() == first.json()
    )
    clock += timedelta(seconds=1)
    again = client.post(path, headers=headers, json=course_payload())
    assert again.status_code == 201 and again.json()["id"] != first.json()["id"]


def test_route_metadata_matches_contract(client: TestClient) -> None:
    with open("openapi.yaml", encoding="utf-8") as file:
        expected = yaml.safe_load(file)["paths"]
    actual = client.get("/openapi.json").json()["paths"]
    assert set(actual) == set(expected)
    for path, methods in expected.items():
        assert set(actual[path]) == set(methods)
        for method, operation in methods.items():
            implemented = actual[path][method]
            assert implemented["operationId"] == operation["operationId"]
            assert set(implemented["responses"]) == set(operation["responses"])
            assert implemented["security"] == [{"bearerAuth": []}]


def test_enrollment_operations(client: TestClient) -> None:
    course_id = course(client, status="DRAFT")
    item = f"{BASE}/courses/{course_id}"
    path = f"{item}/students/{STUDENT}"
    headers = auth("admin", ADMIN, key=uuid4())
    first = client.post(path, headers=headers)
    assert first.status_code == 201
    assert client.post(path, headers=headers).json() == first.json()
    error(
        client.post(path, headers=auth("admin", ADMIN, key=uuid4())),
        409,
        "STUDENT_ALREADY_ENROLLED",
    )
    assert client.get(f"{item}/students", headers=auth("professor", TEACHER)).json()[
        "data"
    ] == [{"id": str(STUDENT), "full_name": "Студент", "role": "student"}]
    error(client.get(item, headers=auth("student", STUDENT)), 403, "ACCESS_DENIED")
    assert (
        client.patch(item, json={"status": "ACTIVE"}, headers=headers).status_code
        == 200
    )
    assert client.get(item, headers=auth("student", STUDENT)).status_code == 200
    error(client.delete(item, headers=headers), 409, "COURSE_NOT_EMPTY")
    assert client.delete(path, headers=headers).status_code == 204
    error(client.delete(path, headers=headers), 404, "ENROLLMENT_NOT_FOUND")


def test_assignment_operations(client: TestClient) -> None:
    course_id = course(client)
    enroll(client, course_id)
    path = f"{BASE}/assignments"
    teacher = auth("professor", TEACHER)
    key_headers = auth("professor", TEACHER, key=uuid4())
    error(
        client.post(
            path,
            json=assignment_payload(client.app, course_id, date_end="2000-01-01"),
            headers=key_headers,
        ),
        422,
        "VALIDATION_ERROR",
    )
    assignment_id = assignment(
        client, course_id, materials_url="https://example.org/material"
    )
    item = f"{path}/{assignment_id}"
    student = auth("student", STUDENT)
    assert client.get(item, headers=student).json()["attempts_limit"] == 3
    listed = client.get(
        path, params={"course_id": course_id, "sort": "title:asc"}, headers=student
    )
    assert listed.json()["pagination"]["total"] == 1
    assert (
        client.patch(item, json={"materials_url": None}, headers=teacher).json()[
            "materials_url"
        ]
        is None
    )
    error(
        client.patch(item, json={"date_end": "2000-01-01"}, headers=teacher),
        422,
        "VALIDATION_ERROR",
    )
    assert client.delete(item, headers=teacher).status_code == 204
    error(client.get(item, headers=student), 404, "ASSIGNMENT_NOT_FOUND")


def test_submissions_and_automatic_review(client: TestClient) -> None:
    course_id = course(client)
    enroll(client, course_id)
    assignment_id = assignment(client, course_id, attempts_limit=4)
    key = uuid4()
    accepted = submit(client, assignment_id, key=key)
    assert accepted.status_code == 201 and accepted.json()["status"] == "SUBMITTED"
    assert submit(client, assignment_id, key=key).json() == accepted.json()
    path = accepted.headers["Location"]
    student = auth("student", STUDENT)
    teacher = auth("professor", TEACHER)
    assert client.get(path, headers=student).json()["status"] == "COMPLETED"
    error(
        client.get(path, headers=auth("student", OTHER_STUDENT)), 403, "ACCESS_DENIED"
    )
    assert client.get(f"{path}/artifacts", headers=student).json()["url"] == ARTIFACT
    assert client.get(f"{path}/review", headers=student).json()["type"] == "auto"
    error(
        client.patch(f"{path}/review", json={"mark": 9}, headers=teacher),
        409,
        "REVIEW_NOT_ALLOWED",
    )
    for _ in range(3):
        assert submit(client, assignment_id).status_code == 201
    error(submit(client, assignment_id), 409, "ATTEMPTS_LIMIT_EXCEEDED")
    assignment_path = f"{BASE}/assignments/{assignment_id}"
    error(
        client.patch(assignment_path, json={"attempts_limit": 3}, headers=teacher),
        409,
        "ATTEMPTS_LIMIT_TOO_LOW",
    )
    error(
        client.delete(assignment_path, headers=teacher),
        409,
        "ASSIGNMENT_HAS_SUBMISSIONS",
    )
    close_assignment(client, assignment_id)
    error(submit(client, assignment_id), 409, "SUBMISSION_DEADLINE_PASSED")
    updated = client.patch(f"{path}/review", json={"mark": 9}, headers=teacher)
    assert (
        updated.status_code == 200
        and updated.json()["type"] == "manual"
        and updated.json()["mark"] == 9
    )


def test_manual_review() -> None:
    with TestClient(
        make_app(MockTransport(lambda _: Response(200, json={})))
    ) as client:
        course_id = course(client)
        enroll(client, course_id)
        assignment_id = assignment(client, course_id)
        accepted = submit(client, assignment_id)
        path = accepted.headers["Location"]
        student = auth("student", STUDENT)
        teacher = auth("professor", TEACHER, key=uuid4())
        error(
            client.get(f"{path}/artifacts", headers=student), 409, "ARTIFACTS_NOT_READY"
        )
        error(client.get(f"{path}/review", headers=student), 404, "REVIEW_NOT_FOUND")
        close_assignment(client, assignment_id)
        first = client.post(f"{path}/review", json=REVIEW, headers=teacher)
        assert first.status_code == 201 and first.json()["type"] == "manual"
        assert (
            client.post(f"{path}/review", json=REVIEW, headers=teacher).json()
            == first.json()
        )
        error(
            client.post(
                f"{path}/review",
                json=REVIEW,
                headers=auth("professor", TEACHER, key=uuid4()),
            ),
            409,
            "REVIEW_ALREADY_EXISTS",
        )
        assert client.get(f"{path}/review", headers=student).json() == first.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("slots", [1, 2])
async def test_checker_concurrency(slots: int, monkeypatch: pytest.MonkeyPatch) -> None:
    active = peak = attempts = 0
    observed: list[str] = []
    all_started = asyncio.Event()
    send = Checker.send

    async def tracked_send(checker: Checker, request: Request) -> Response:
        nonlocal attempts
        attempts += 1
        if attempts == 3:
            all_started.set()
        return await send(checker, request)

    monkeypatch.setattr(Checker, "send", tracked_send)

    async def check(request: Request) -> Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        observed.append(request.headers["X-Request-ID"])
        try:
            # ждём все три сдачи перед освобождением первого слота
            await all_started.wait()
            return Response(200, json={})
        finally:
            active -= 1

    app = make_app(MockTransport(check), slots=slots, timeout=5)
    async with (
        lifespan_app(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
    ):
        created = await client.post(
            f"{BASE}/courses",
            json=course_payload(),
            headers=auth("admin", ADMIN, key=uuid4()),
        )
        course_id = created.json()["id"]
        enrolled = await client.post(
            f"{BASE}/courses/{course_id}/students/{STUDENT}",
            headers=auth("admin", ADMIN, key=uuid4()),
        )
        assert enrolled.status_code == 201
        task = await client.post(
            f"{BASE}/assignments",
            json=assignment_payload(app, course_id),
            headers=auth("professor", TEACHER, key=uuid4()),
        )
        body = {"assignment_id": task.json()["id"], "repository_url": REPO}
        headers = [
            {**auth("student", STUDENT, key=uuid4()), "X-Request-ID": str(uuid4())}
            for _ in range(3)
        ]
        results = await asyncio.gather(
            *[
                client.post(f"{BASE}/submissions", json=body, headers=entry)
                for entry in [*headers, headers[0]]
            ]
        )
        assert all(
            r.status_code == 201 and r.json()["status"] == "SUBMITTED" for r in results
        )
        assert results[0].json() == results[-1].json()
        assert peak == slots
        assert sorted(observed) == sorted(h["X-Request-ID"] for h in headers)
        for response in results[:3]:
            finished = await client.get(
                response.headers["Location"], headers=auth("student", STUDENT)
            )
            assert finished.json()["status"] == "COMPLETED"


def test_checker_timeout_releases_slot() -> None:
    calls = 0

    async def check(request: Request) -> Response:
        nonlocal calls
        assert json.loads(request.content)["repository_url"] == REPO
        calls += 1
        if calls == 1:
            await asyncio.sleep(0.1)
        return Response(200, json={})

    with TestClient(make_app(MockTransport(check), slots=1, timeout=0.02)) as client:
        course_id = course(client)
        enroll(client, course_id)
        assignment_id = assignment(client, course_id)
        for status in ("FAILED", "COMPLETED"):
            accepted = submit(client, assignment_id)
            result = client.get(
                accepted.headers["Location"], headers=auth("student", STUDENT)
            )
            assert result.json()["status"] == status


def test_restart_and_idempotency():
    calls = []

    def check(req):
        calls.append(req.headers["Idempotency-Key"])
        return Response(200, json={"review": REVIEW})

    key = uuid4()
    with TestClient(make_app(MockTransport(check))) as api:
        course_id = course(api)
        enroll(api, course_id)
        task_id = assignment(api, course_id)
        first = submit(api, task_id, key=key)
        assert first.status_code == 201
    with TestClient(make_app(MockTransport(check))) as api:
        result = api.get(first.headers["Location"], headers=auth("student", STUDENT))
        if not get_settings().database_url:
            assert result.status_code == 404
            return
        duplicate = submit(api, task_id, key=key)
        assert first.json() == duplicate.json()
        assert calls == [first.json()["id"]]
        assert result.json()["status"] == "COMPLETED"
        assert result.json()["review_id"]
