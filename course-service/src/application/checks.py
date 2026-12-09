"""Доставка запросов на проверку из транзакционной очереди."""

import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, HttpUrl

from generated.models import ReviewCreate, ReviewType, Submission, SubmissionStatus
from src.application.ports import Event, Repositories, UnitOfWork
from src.application.reviews import add_review
from src.application.rules import now

logger = logging.getLogger(__name__)


class CheckFailed(Exception):
    """Клиент не смог получить результат."""


class CheckResult(BaseModel):
    """Данные для обновления сдачи."""

    model_config = ConfigDict(extra="forbid")
    review: ReviewCreate | None = None
    artifacts_url: HttpUrl | None = None


class CheckService(Protocol):  # pylint: disable=too-few-public-methods
    """Внешняя проверка кода."""

    async def check(
        self, submission: Submission, request_id: str
    ) -> CheckResult | None:
        """Получить результат проверки."""


async def finish(
    uow: Repositories, submission: Submission, result: CheckResult | None
) -> None:
    """Сохранить результат и убрать событие за одну транзакцию."""
    status = SubmissionStatus.FAILED if result is None else SubmissionStatus.COMPLETED
    finished = submission.model_copy(
        update={
            "status": status,
            "artifacts_url": result.artifacts_url if result else None,
            "updated_at": now(),
        }
    )
    await uow.submissions.save(finished)
    if result and result.review is not None:
        await add_review(uow, finished, result.review, ReviewType.auto)
    await uow.outbox.remove(submission.id)


class Dispatcher:
    """Сетевой вызов выполняется между двумя короткими транзакциями."""

    def __init__(self, db: UnitOfWork, checker: CheckService, lease: float) -> None:
        self.db = db
        self.checker = checker
        self.lease = timedelta(seconds=lease)

    async def claim(self, submission_id: UUID) -> tuple[Event, Submission] | None:
        """Занять событие, если его ещё никто не обрабатывает."""
        async with self.db() as uow:
            event = await uow.outbox.get(submission_id)
            stamp = now()
            if event is None or (
                event.claimed_at and event.claimed_at >= stamp - self.lease
            ):
                return None
            submission = await uow.submissions.get(submission_id)
            if submission is None:
                raise LookupError(submission_id)
            event = replace(event, claimed_at=stamp)
            await uow.outbox.save(event)
            current = submission.model_copy(
                update={"status": SubmissionStatus.PROCESSING, "updated_at": stamp}
            )
            await uow.submissions.save(current)
            return event, submission

    async def process(self, submission_id: UUID) -> None:
        """Не перезаписывать результат, если событие успел забрать другой обработчик."""
        claimed = await self.claim(submission_id)
        if claimed is None:
            return
        event, previous = claimed
        try:
            result = await self.checker.check(previous, event.request_id)
            if result is None:
                # После 202 событие остаётся в очереди до прихода вебхука.
                return
        except CheckFailed as exc:
            logger.warning(
                "Check failed: request_id=%s error=%s", event.request_id, exc
            )
            if previous.status == SubmissionStatus.PROCESSING:
                # После 202 сбой повторного запроса не отменяет ожидаемый вебхук.
                return
            result = None
        async with self.db() as uow:
            if await uow.outbox.get(submission_id) == event:
                await finish(uow, previous, result)

    async def recover(self) -> None:
        """Подобрать события, оставшиеся после прерывания процесса."""
        async with self.db() as uow:
            ids = await uow.outbox.pending(now() - self.lease)
        for submission_id in ids:
            await self.process(submission_id)

    async def run(self, interval: float) -> None:
        """Периодически проверять очередь после запуска сервиса."""
        while True:
            await asyncio.sleep(interval)
            try:
                await self.recover()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Не удалось обработать очередь проверок")
