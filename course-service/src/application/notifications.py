"""Фиксация итоговых уведомлений сервиса проверки."""

from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from generated.models import SubmissionStatus
from src.application.checks import CheckResult, finish
from src.application.ports import Receipt, UnitOfWork
from src.application.rules import now
from src.core.errors import ApiError, conflict


class Completed(CheckResult):
    """Успешная обработка, которая может включать автоматическую оценку."""

    status: Literal["COMPLETED"]
    submission_id: UUID
    event_id: UUID


class Failed(BaseModel):
    """Ошибка обработки без оценки и артефактов."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["FAILED"]
    submission_id: UUID
    event_id: UUID


async def receive(event: Completed | Failed, db: UnitOfWork) -> None:
    """Отвечать на повторы без повторного изменения сдачи."""
    digest = sha256(event.model_dump_json().encode()).hexdigest()
    async with db() as uow:
        previous = await uow.inbox.get(event.event_id)
        if previous is not None:
            if previous.digest != digest:
                raise conflict("EVENT_CONFLICT", "Данные принятого события изменились")
            return
        submission = await uow.submissions.get(event.submission_id)
        if submission is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "Сдача не найдена")
        if submission.status != SubmissionStatus.PROCESSING:
            raise conflict("CHECK_NOT_PENDING", "Сдача не ожидает результата")

        result = None
        if isinstance(event, Completed):
            result = CheckResult(review=event.review, artifacts_url=event.artifacts_url)
        await finish(uow, submission, result)
        await uow.inbox.add(Receipt(event.event_id, submission.id, digest, now()))
