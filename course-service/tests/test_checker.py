"""повторные запросы и переходы между состояниями Circuit Breaker"""

import asyncio
import json
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from pydantic import AnyUrl

from generated.models import Submission, SubmissionStatus
from src.application.checks import CheckFailed, CheckResult
from src.core.checker import Checker
from src.core.config import CheckerSettings

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]


@pytest.fixture
def submission() -> Submission:
    stamp = datetime.now(UTC)
    return Submission(
        id=uuid4(),
        assignment_id=uuid4(),
        student_id=uuid4(),
        status=SubmissionStatus.SUBMITTED,
        repository_url=AnyUrl("https://example.org/solution"),
        review_id=None,
        artifacts_url=None,
        submitted_at=stamp,
        created_at=stamp,
        updated_at=stamp,
    )


async def test_retry_preserves_request(submission: Submission) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("connection refused")
        if len(calls) == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        checker = Checker(client, CheckerSettings(retries=2, backoff=0))
        request_id = str(uuid4())
        assert await checker.check(submission, request_id) == CheckResult()
        assert len(calls) == 3
        for request in calls:
            assert request.headers["Idempotency-Key"] == str(submission.id)
            assert request.headers["X-Request-ID"] == request_id
            assert json.loads(request.content) == {
                "submission_id": str(submission.id),
                "repository_url": str(submission.repository_url),
            }


async def test_no_retry_for_invalid_response_or_unsafe_post(
    submission: Submission,
) -> None:
    responses = iter(
        [
            httpx.Response(503),
            httpx.Response(422),
            httpx.Response(200, json={"review": {"mark": 20}}),
            httpx.Response(202),
        ]
    )
    transport = httpx.MockTransport(lambda _: next(responses))
    async with httpx.AsyncClient(transport=transport) as client:
        checker = Checker(client, CheckerSettings(backoff=0))
        with pytest.raises(CheckFailed):
            await checker.send(client.build_request("POST", "https://example.org"))
        with pytest.raises(CheckFailed, match="422"):
            await checker.check(submission, "1")
        with pytest.raises(CheckFailed, match="Некорректный результат"):
            await checker.check(submission, "2")
        assert await checker.check(submission, "3") is None


async def test_circuit_breaker(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 100.0
    monkeypatch.setattr("src.core.checker.monotonic", lambda: clock)
    calls = 0
    probe_started = asyncio.Event()
    finish_probe = asyncio.Event()

    async def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 6:
            return httpx.Response(500)
        if calls == 7:
            probe_started.set()
            await finish_probe.wait()
        return httpx.Response(200)

    settings = CheckerSettings(
        retries=1, backoff=0, failure_threshold=2, reset_timeout=5
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        checker = Checker(client, settings)
        request = client.build_request("GET", "https://example.org")
        for _ in range(2):
            with pytest.raises(CheckFailed):
                await checker.send(request)
        with pytest.raises(CheckFailed, match="приостановлены"):
            await checker.send(request)
        assert calls == 4

        clock += 5
        with pytest.raises(CheckFailed):
            await checker.send(request)
        assert calls == 6
        clock += 5
        probe = asyncio.create_task(checker.send(request))
        await asyncio.wait_for(probe_started.wait(), timeout=1)
        with pytest.raises(CheckFailed, match="приостановлены"):
            await checker.send(request)
        finish_probe.set()
        assert (await probe).status_code == 200
        assert (await checker.send(request)).status_code == 200
        assert calls == 8


async def test_late_success_does_not_close_circuit() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/slow":
            started.set()
            await release.wait()
            return httpx.Response(200)
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        checker = Checker(client, CheckerSettings(failure_threshold=1, retries=0))
        request = client.build_request("GET", "https://example.org/slow")
        old = asyncio.create_task(checker.send(request))
        await asyncio.wait_for(started.wait(), timeout=1)
        with pytest.raises(CheckFailed):
            await checker.send(client.build_request("GET", "https://example.org"))
        release.set()
        assert (await old).status_code == 200
        with pytest.raises(CheckFailed, match="приостановлены"):
            await checker.send(request)
