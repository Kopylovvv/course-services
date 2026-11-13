"""Приём и просмотр решений."""

from datetime import date
from uuid import UUID, uuid4

from generated.models import (
    Artifacts,
    Assignment,
    CourseStatus,
    Submission,
    SubmissionCreate,
    SubmissionStatus,
)
from src.application.ports import Event, Post, Repositories, UnitOfWork
from src.application.queries import validate_url
from src.application.rules import assignment_for, now, once, submission_for
from src.core.auth import Principal
from src.core.errors import conflict


async def check_attempt(
    uow: Repositories, assignment: Assignment, student_id: UUID, today: date
) -> None:
    """Проверить доступность задания и оставшиеся попытки."""
    course = await uow.courses.get(assignment.course_id)
    if course is None or course.status != CourseStatus.ACTIVE:
        raise conflict("COURSE_NOT_ACTIVE", "Курс не принимает решения")
    if today < assignment.date_start:
        raise conflict("SUBMISSION_NOT_STARTED", "Приём решений ещё не начался")
    if today > assignment.date_end:
        raise conflict("SUBMISSION_DEADLINE_PASSED", "Срок приёма решений завершён")
    if (
        await uow.submissions.attempts(assignment.id, student_id)
        >= assignment.attempts_limit
    ):
        raise conflict("ATTEMPTS_LIMIT_EXCEEDED", "Лимит попыток исчерпан")


async def create_submission(
    payload: SubmissionCreate,
    post: Post,
    actor: Principal,
    db: UnitOfWork,
) -> tuple[Submission, bool]:
    """За одну транзакцию записать сдачу, событие и ответ на повторный POST."""
    actor.require("student")
    validate_url(payload.repository_url)
    async with db() as uow:
        assignment = await assignment_for(uow, payload.assignment_id, actor)

        async def create() -> Submission:
            await check_attempt(uow, assignment, actor.sub, post.today)
            stamp = now()
            submission = Submission(
                id=uuid4(),
                assignment_id=assignment.id,
                repository_url=payload.repository_url,
                student_id=actor.sub,
                status=SubmissionStatus.SUBMITTED,
                review_id=None,
                artifacts_url=None,
                submitted_at=stamp,
                created_at=stamp,
                updated_at=stamp,
            )
            await uow.submissions.save(submission)
            await uow.outbox.save(Event(submission.id, post.request_id))
            return submission

        return await once(
            uow,
            (actor.sub, "create_submission", post.key),
            payload.model_dump_json(exclude_unset=True),
            Submission,
            create,
        )


async def get_submission(
    submission_id: UUID, actor: Principal, db: UnitOfWork
) -> Submission:
    """Вернуть доступную сдачу."""
    async with db() as uow:
        return await submission_for(uow, submission_id, actor)


async def get_artifacts(
    submission_id: UUID, actor: Principal, db: UnitOfWork
) -> Artifacts:
    """Найти результаты проверки."""
    actor.require("professor", "student")
    submission = await get_submission(submission_id, actor, db)
    if submission.artifacts_url is None:
        raise conflict("ARTIFACTS_NOT_READY", "Артефакты недоступны")
    return Artifacts(submission_id=submission.id, url=submission.artifacts_url)
