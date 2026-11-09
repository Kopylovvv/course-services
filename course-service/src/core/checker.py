"""Асинхронные запросы к сервису проверки."""

import asyncio
import logging

from httpx2 import AsyncClient, HTTPError
from pydantic import BaseModel, ConfigDict, HttpUrl

from generated.models import ReviewCreate, ReviewType, Submission, SubmissionStatus
from src.core.config import CheckerSettings
from src.core.store import Store, now

logger = logging.getLogger(__name__)


class CheckResult(BaseModel):
    """Результат, возвращаемый проверяющим сервисом."""

    model_config = ConfigDict(extra="forbid")
    review: ReviewCreate | None = None
    artifacts_url: HttpUrl | None = None


class Checker:
    """HTTP-клиент с общим лимитом одновременных запросов."""

    def __init__(self, client: AsyncClient, settings: CheckerSettings) -> None:
        self.client = client
        self.settings = settings
        self.slots = asyncio.Semaphore(settings.concurrency)

    async def check(self, submission: Submission, request_id: str) -> CheckResult:
        """Получить результат с ограничением времени запроса."""
        async with self.slots, asyncio.timeout(self.settings.timeout):
            response = await self.client.post(
                str(self.settings.url),
                json={
                    "submission_id": str(submission.id),
                    "repository_url": str(submission.repository_url),
                },
                headers={"X-Request-ID": request_id},
            )
            response.raise_for_status()
            return CheckResult.model_validate_json(response.content)

    async def process(self, db: Store, submission: Submission, request_id: str) -> None:
        """Обновить статус сдачи до и после запроса."""
        async with db.lock:
            db.submissions[submission.id] = submission.model_copy(
                update={"status": SubmissionStatus.PROCESSING, "updated_at": now()}
            )

        try:
            result = await self.check(submission, request_id)
        except (HTTPError, TimeoutError, ValueError) as exc:
            logger.warning(
                "Check failed: request_id=%s error=%s", request_id, type(exc).__name__
            )
            async with db.lock:
                current = db.submissions[submission.id]
                db.submissions[submission.id] = current.model_copy(
                    update={"status": SubmissionStatus.FAILED, "updated_at": now()}
                )
            return

        async with db.lock:
            current = db.submissions[submission.id]
            finished = current.model_copy(
                update={
                    "status": SubmissionStatus.COMPLETED,
                    "artifacts_url": result.artifacts_url,
                    "updated_at": now(),
                }
            )
            db.submissions[submission.id] = finished
            if result.review is not None:
                db.add_review(finished, result.review, ReviewType.auto)
