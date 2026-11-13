"""Асинхронные запросы к сервису проверки."""

import asyncio

from httpx2 import AsyncClient, HTTPError

from generated.models import Submission
from src.application.checks import CheckFailed, CheckResult
from src.core.config import CheckerSettings


class Checker:  # pylint: disable=too-few-public-methods
    """HTTP-клиент с общим лимитом одновременных запросов."""

    def __init__(self, client: AsyncClient, settings: CheckerSettings) -> None:
        self.client = client
        self.settings = settings
        self.slots = asyncio.Semaphore(settings.concurrency)

    async def check(self, submission: Submission, request_id: str) -> CheckResult:
        """Получить результат с ограничением времени запроса."""
        try:
            async with self.slots, asyncio.timeout(self.settings.timeout):
                response = await self.client.post(
                    str(self.settings.url),
                    json={
                        "submission_id": str(submission.id),
                        "repository_url": str(submission.repository_url),
                    },
                    headers={
                        "X-Request-ID": request_id,
                        "Idempotency-Key": str(submission.id),
                    },
                )
                response.raise_for_status()
                return CheckResult.model_validate_json(response.content)
        except (HTTPError, TimeoutError, ValueError) as exc:
            raise CheckFailed(type(exc).__name__) from exc
