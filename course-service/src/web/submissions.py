"""Сдачи, артефакты и проверки."""

from typing import cast
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from generated.models import (
    Artifacts,
    CourseStatus,
    Review,
    ReviewCreate,
    ReviewPatch,
    ReviewType,
    Submission,
    SubmissionCreate,
    SubmissionStatus,
)
from src.core.checker import Checker
from src.core.errors import conflict
from src.core.store import now
from src.web.api import (
    API_ERRORS,
    CONFLICT,
    CREATED,
    NOT_FOUND,
    Actor,
    Database,
    IdempotencyKey,
    created,
    get_store,
    patch_fields,
    request_id,
    validate_url,
)

router = APIRouter(
    prefix="/api/v1/submissions", tags=["Submissions"], responses=API_ERRORS
)


@router.post(
    "",
    status_code=201,
    response_model=Submission,
    responses=NOT_FOUND | CONFLICT | CREATED,
)
async def create_submission(
    payload: SubmissionCreate,
    key: IdempotencyKey,
    actor: Actor,
    request: Request,
    background: BackgroundTasks,
) -> JSONResponse:
    """Принять решение на проверку."""
    actor.require("student")
    validate_url(payload.repository_url)
    db = await get_store(request)
    async with db.lock:
        assignment = db.assignment(payload.assignment_id, actor)
        course = db.courses[assignment.course_id]

        def create() -> Submission:
            if course.status != CourseStatus.ACTIVE:
                raise conflict("COURSE_NOT_ACTIVE", "Курс не принимает решения")
            today = db.today()
            if today < assignment.date_start:
                raise conflict("SUBMISSION_NOT_STARTED", "Приём решений ещё не начался")
            if today > assignment.date_end:
                raise conflict(
                    "SUBMISSION_DEADLINE_PASSED", "Срок приёма решений завершён"
                )
            attempts = sum(
                s.assignment_id == assignment.id and s.student_id == actor.sub
                for s in db.submissions.values()
            )
            if attempts >= assignment.attempts_limit:
                raise conflict("ATTEMPTS_LIMIT_EXCEEDED", "Лимит попыток исчерпан")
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
            db.submissions[submission.id] = submission
            return submission

        submission, is_new = db.once(
            (actor.sub, "create_submission", key),
            payload.model_dump_json(exclude_unset=True),
            create,
        )
    if is_new:
        checker = cast(Checker, request.app.state.checker)
        background.add_task(checker.process, db, submission, str(request_id.get()))
    return created(submission, f"/api/v1/submissions/{submission.id}")


@router.get("/{submission_id}", responses=NOT_FOUND)
async def get_submission(submission_id: UUID, actor: Actor, db: Database) -> Submission:
    """Вернуть сдачу."""
    async with db.lock:
        return db.submission(submission_id, actor)


@router.get("/{submission_id}/artifacts", responses=NOT_FOUND | CONFLICT)
async def get_submission_artifacts(
    submission_id: UUID, actor: Actor, db: Database
) -> Artifacts:
    """Вернуть ссылку на результаты проверки."""
    actor.require("professor", "student")
    async with db.lock:
        submission = db.submission(submission_id, actor)
        if submission.artifacts_url is None:
            raise conflict("ARTIFACTS_NOT_READY", "Артефакты недоступны")
        return Artifacts(submission_id=submission.id, url=submission.artifacts_url)


@router.post(
    "/{submission_id}/review",
    tags=["Reviews"],
    status_code=201,
    response_model=Review,
    responses=NOT_FOUND | CONFLICT | CREATED,
)
async def create_submission_review(
    submission_id: UUID,
    payload: ReviewCreate,
    key: IdempotencyKey,
    actor: Actor,
    db: Database,
) -> JSONResponse:
    """Создать ручную проверку."""
    actor.require("professor")
    async with db.lock:
        submission = db.submission(submission_id, actor)

        def create() -> Review:
            db.check_review_time(submission)
            if submission.review_id is not None:
                raise conflict("REVIEW_ALREADY_EXISTS", "Проверка уже существует")
            return db.add_review(submission, payload, ReviewType.manual)

        fingerprint = f"{submission_id}:{payload.model_dump_json(exclude_unset=True)}"
        review, _ = db.once(
            (actor.sub, "create_submission_review", key), fingerprint, create
        )
    return created(review, f"/api/v1/submissions/{submission_id}/review")


@router.get("/{submission_id}/review", tags=["Reviews"], responses=NOT_FOUND)
async def get_submission_review(
    submission_id: UUID, actor: Actor, db: Database
) -> Review:
    """Вернуть результат проверки."""
    actor.require("professor", "student")
    async with db.lock:
        return db.review(db.submission(submission_id, actor))


@router.patch(
    "/{submission_id}/review", tags=["Reviews"], responses=NOT_FOUND | CONFLICT
)
async def patch_submission_review(
    submission_id: UUID, payload: ReviewPatch, actor: Actor, db: Database
) -> Review:
    """Изменить проверку и отметить её как ручную."""
    actor.require("professor")
    changes = patch_fields(payload)
    async with db.lock:
        submission = db.submission(submission_id, actor)
        review = db.review(submission)
        db.check_review_time(submission)
        updated = review.model_copy(
            update={**changes, "type": ReviewType.manual, "updated_at": now()}
        )
        db.reviews[review.id] = updated
        return updated
