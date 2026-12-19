"""приём подписанных уведомлений, повторы и сбои между транзакциями"""

import hashlib
import hmac
import json
import time
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from httpx import MockTransport, Response
from pydantic import SecretStr

from src.core.config import WebhookSettings, get_settings
from src.db.events import Inbox
from src.web.webhooks import router
from tests.test_api import (
    ARTIFACT,
    REVIEW,
    STUDENT,
    assignment,
    auth,
    course,
    enroll,
    make_app,
    submit,
)

pytestmark = pytest.mark.integration

PATH = "/webhooks/checker"
KEY = b"webhook-test-secret-separate-from-auth"


def app_with_checker(key=KEY):
    app = make_app(MockTransport(lambda _: Response(202)))
    app.state.settings.webhook = WebhookSettings(secret=SecretStr(key.decode()))
    app.include_router(router)
    return app


def signed(body, timestamp=None):
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    message = stamp.encode() + b"." + body
    return {
        "Content-Type": "application/json",
        "X-Timestamp": stamp,
        "X-Signature": "sha256=" + hmac.new(KEY, message, hashlib.sha256).hexdigest(),
    }


def deliver(api, event, timestamp=None):
    body = json.dumps(event, ensure_ascii=False).encode()
    return api.post(PATH, content=body, headers=signed(body, timestamp))


def start(api):
    course_id = course(api)
    enroll(api, course_id)
    task_id = assignment(api, course_id)
    response = submit(api, task_id)
    path = response.headers["Location"]
    assert (
        api.get(path, headers=auth("student", STUDENT)).json()["status"] == "PROCESSING"
    )
    return path, {
        "event_id": str(uuid4()),
        "submission_id": response.json()["id"],
        "status": "COMPLETED",
        "review": REVIEW,
        "artifacts_url": ARTIFACT,
    }


@pytest.fixture
def sqlite_file(tmp_path, monkeypatch, isolate_database):
    monkeypatch.setenv(
        "DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'webhooks.db'}"
    )
    get_settings.cache_clear()
    command.upgrade(Config("alembic.ini"), "head")


def test_webhook_after_two_restarts(sqlite_file):
    with TestClient(app_with_checker()) as api:
        path, event = start(api)
    with TestClient(app_with_checker()) as api:
        response = deliver(api, event)
        assert response.status_code == 204 and not response.content
        first = api.get(path, headers=auth("student", STUDENT)).json()
        assert first["status"] == "COMPLETED" and first["artifacts_url"] == ARTIFACT
        assert first["review_id"]
    with TestClient(app_with_checker()) as api:
        assert deliver(api, event).status_code == 204
        altered = {**event, "review": {**REVIEW, "mark": 1}}
        assert deliver(api, altered).status_code == 409
        assert deliver(api, {**event, "event_id": str(uuid4())}).status_code == 409
        assert api.get(path, headers=auth("student", STUDENT)).json() == first
        review = api.get(path + "/review", headers=auth("student", STUDENT)).json()
        assert review["id"] == first["review_id"] and review["mark"] == REVIEW["mark"]


def test_failed_receipt_does_not_lose_event(sqlite_file, monkeypatch):
    async def fail(_self, _receipt):
        raise RuntimeError("Запись не удалась")

    with TestClient(app_with_checker(), raise_server_exceptions=False) as api:
        path, event = start(api)
        with monkeypatch.context() as patch:
            patch.setattr(Inbox, "add", fail)
            assert deliver(api, event).status_code == 500
        current = api.get(path, headers=auth("student", STUDENT)).json()
        assert current["status"] == "PROCESSING" and current["review_id"] is None
        assert deliver(api, event).status_code == 204


def test_reject_invalid_signatures_and_process_failure():
    with TestClient(app_with_checker()) as api:
        path, event = start(api)
        body = json.dumps(event).encode()
        assert api.post(PATH, json=event).status_code == 401
        assert (
            api.post(PATH, content=body + b" ", headers=signed(body)).status_code == 401
        )
        for stamp in (int(time.time()) - 600, int(time.time()) + 600, "bad"):
            assert deliver(api, event, stamp).status_code == 401
        repeated = [*signed(body).items(), ("X-Signature", "sha256=0")]
        assert api.post(PATH, content=body, headers=repeated).status_code == 401
        assert deliver(api, {**event, "submission_id": str(uuid4())}).status_code == 404
        assert deliver(api, {**event, "status": "FAILED"}).status_code == 422
        failed = {k: event[k] for k in ("event_id", "submission_id")}
        failed["status"] = "FAILED"
        assert deliver(api, failed).status_code == 204
        assert deliver(api, failed).status_code == 204
        assert (
            api.get(path, headers=auth("student", STUDENT)).json()["status"] == "FAILED"
        )


def test_webhook_requires_own_secret():
    with TestClient(app_with_checker(b"")) as api:
        assert deliver(api, {}).status_code == 503
