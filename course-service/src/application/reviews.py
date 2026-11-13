"""Ручная и автоматическая проверка решений."""

from datetime import date
from uuid import UUID, uuid4

from generated.models import (
    Review,
    ReviewCreate,
    ReviewPatch,
    ReviewType,
    Submission,
    SubmissionStatus,
)
from src.application.ports import Post, Repositories, UnitOfWork
from src.application.queries import patch_fields
from src.application.rules import now, once, submission_for
from src.core.auth import Principal
from src.core.errors import ApiError, conflict


async def check_time(uow: Repositories, submission: Submission, today: date) -> None:
    """Преподаватель может выставить оценку после дедлайна и обработки сдачи."""
    assignment = await uow.assignments.get(submission.assignment_id)
    if (
        assignment is None
        or today <= assignment.date_end
        or submission.status != SubmissionStatus.COMPLETED
    ):
        raise conflict(
            "REVIEW_NOT_ALLOWED",
            "Дождитесь окончания срока сдачи и завершения обработки",
        )


async def review_for(uow: Repositories, submission_id: UUID) -> Review:
    """Получить сохранённую проверку."""
    review = await uow.reviews.get(submission_id)
    if review is None:
        raise ApiError(404, "REVIEW_NOT_FOUND", "Проверка не найдена")
    return review


async def add_review(
    uow: Repositories, submission: Submission, payload: ReviewCreate, kind: ReviewType
) -> Review:
    """Связать сдачу с новой проверкой."""
    stamp = now()
    review = Review(
        id=uuid4(),
        submission_id=submission.id,
        type=kind,
        created_at=stamp,
        updated_at=stamp,
        **payload.model_dump(),
    )
    await uow.reviews.save(review)
    await uow.submissions.save(
        submission.model_copy(
            update={"review_id": review.id, "updated_at": stamp},
        )
    )
    return review


async def create_review(
    submission_id: UUID,
    payload: ReviewCreate,
    post: Post,
    actor: Principal,
    db: UnitOfWork,
) -> Review:
    """Проверить срок и не допустить второй оценки за одну сдачу."""
    actor.require("professor")
    async with db() as uow:
        submission = await submission_for(uow, submission_id, actor)

        async def create() -> Review:
            await check_time(uow, submission, post.today)
            if submission.review_id is not None:
                raise conflict("REVIEW_ALREADY_EXISTS", "Проверка уже существует")
            return await add_review(uow, submission, payload, ReviewType.manual)

        fingerprint = f"{submission_id}:{payload.model_dump_json(exclude_unset=True)}"
        review, _ = await once(
            uow,
            (actor.sub, "create_submission_review", post.key),
            fingerprint,
            Review,
            create,
        )
        return review


async def get_review(submission_id: UUID, actor: Principal, db: UnitOfWork) -> Review:
    """Получить оценку от имени студента или преподавателя."""
    actor.require("professor", "student")
    async with db() as uow:
        await submission_for(uow, submission_id, actor)
        return await review_for(uow, submission_id)


async def patch_review(
    submission_id: UUID,
    payload: ReviewPatch,
    actor: Principal,
    db: UnitOfWork,
    today: date,
) -> Review:
    """После правки преподавателем проверка считается ручной."""
    actor.require("professor")
    changes = patch_fields(payload)
    async with db() as uow:
        submission = await submission_for(uow, submission_id, actor)
        review = await review_for(uow, submission_id)
        await check_time(uow, submission, today)
        updated = review.model_copy(
            update={**changes, "type": ReviewType.manual, "updated_at": now()}
        )
        await uow.reviews.save(updated)
        return updated
