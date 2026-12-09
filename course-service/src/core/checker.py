"""Отправка сдач во внешний сервис проверки."""

import asyncio
from math import inf
from time import monotonic

import httpx
from pydantic import ValidationError

from generated.models import Submission
from src.application.checks import CheckFailed, CheckResult
from src.core.config import CheckerSettings

RETRYABLE = {408, 429, 500, 502, 503, 504}


class CircuitBreaker:
    """После серии сбоев пропускать только один пробный запрос за интервал."""

    def __init__(self, settings: CheckerSettings) -> None:
        self.settings = settings
        self.failures = 0
        self.generation = 0
        self.probe_at: float | None = None

    def start(self) -> int:
        """Проверить доступность сервиса и занять пробный слот, если пора."""
        if self.probe_at is not None:
            if monotonic() < self.probe_at:
                raise CheckFailed("Вызовы сервиса проверки временно приостановлены")
            self.probe_at = inf
        return self.generation

    def finish(self, generation: int, failed: bool) -> None:
        """Игнорировать ответы запросов, начатых до срабатывания защиты."""
        if generation != self.generation:
            return
        if not failed:
            self.failures = 0
            self.probe_at = None
            return
        self.failures += 1
        if self.failures >= self.settings.failure_threshold:
            self.generation += 1
            self.probe_at = monotonic() + self.settings.reset_timeout


class Checker:
    """Клиент с общим лимитом параллельных проверок."""

    def __init__(self, client: httpx.AsyncClient, settings: CheckerSettings) -> None:
        self.client = client
        self.settings = settings
        self.slots = asyncio.Semaphore(settings.concurrency)
        self.breaker = CircuitBreaker(settings)

    async def _send_with_retries(self, request: httpx.Request) -> httpx.Response:
        repeatable = request.method == "GET" or "Idempotency-Key" in request.headers
        attempt = 0
        while True:
            try:
                async with asyncio.timeout(self.settings.timeout):
                    response = await self.client.send(request)
                if response.status_code not in RETRYABLE:
                    return response
                response.raise_for_status()
            except (httpx.HTTPError, TimeoutError) as exc:
                if not repeatable or attempt >= self.settings.retries:
                    raise CheckFailed("Не удалось получить ответ от сервиса") from exc
                await asyncio.sleep(self.settings.backoff * 2**attempt)
                attempt += 1

    async def send(self, request: httpx.Request) -> httpx.Response:
        """Учитывать в счётчике сбоев только итог запроса со всеми повторами."""
        async with self.slots:
            generation = self.breaker.start()
            failed = True
            try:
                response = await self._send_with_retries(request)
                failed = False
            finally:
                self.breaker.finish(generation, failed)
        if not response.is_success:
            raise CheckFailed(f"Сервис проверки ответил HTTP {response.status_code}")
        return response

    async def check(
        self, submission: Submission, request_id: str
    ) -> CheckResult | None:
        """Вернуть результат или ждать уведомления при ответе 202."""
        identifier = str(submission.id)
        request = self.client.build_request(
            "POST",
            str(self.settings.url),
            json={
                "submission_id": identifier,
                "repository_url": str(submission.repository_url),
            },
            headers={"Idempotency-Key": identifier, "X-Request-ID": request_id},
        )
        response = await self.send(request)
        if response.status_code == 202:
            return None
        try:
            return CheckResult.model_validate_json(response.content)
        except ValidationError as exc:
            raise CheckFailed("Некорректный результат проверки") from exc
