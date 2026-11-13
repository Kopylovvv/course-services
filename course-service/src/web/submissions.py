"""Сдачи, артефакты и проверки."""

from typing import cast
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from generated.models import (
    Artifacts,
    Review,
    ReviewCreate,
    ReviewPatch,
    Submission,
    SubmissionCreate,
)
from src.application import reviews, submissions
from src.application.checks import Dispatcher
from src.web.api import (
    API_ERRORS,
    CONFLICT,
    CREATED,
    NOT_FOUND,
    Actor,
    Database,
    PostInfo,
    Today,
    created,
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
    post: PostInfo,
    actor: Actor,
    request: Request,
    background: BackgroundTasks,
) -> JSONResponse:
    """Принять решение на проверку."""
    dispatcher = cast(Dispatcher, request.app.state.dispatcher)
    submission, is_new = await submissions.create_submission(
        payload,
        post,
        actor,
        dispatcher.db,
    )
    if is_new:
        background.add_task(dispatcher.process, submission.id)
    return created(submission, f"/api/v1/submissions/{submission.id}")


@router.get("/{submission_id}", responses=NOT_FOUND)
async def get_submission(submission_id: UUID, actor: Actor, db: Database) -> Submission:
    """Вернуть сдачу."""
    return await submissions.get_submission(submission_id, actor, db)


@router.get("/{submission_id}/artifacts", responses=NOT_FOUND | CONFLICT)
async def get_submission_artifacts(
    submission_id: UUID, actor: Actor, db: Database
) -> Artifacts:
    """Вернуть ссылку на результаты проверки."""
    return await submissions.get_artifacts(submission_id, actor, db)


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
    post: PostInfo,
    actor: Actor,
    db: Database,
) -> JSONResponse:
    """Создать ручную проверку."""
    review = await reviews.create_review(submission_id, payload, post, actor, db)
    return created(review, f"/api/v1/submissions/{submission_id}/review")


@router.get("/{submission_id}/review", tags=["Reviews"], responses=NOT_FOUND)
async def get_submission_review(
    submission_id: UUID, actor: Actor, db: Database
) -> Review:
    """Вернуть результат проверки."""
    return await reviews.get_review(submission_id, actor, db)


@router.patch(
    "/{submission_id}/review", tags=["Reviews"], responses=NOT_FOUND | CONFLICT
)
async def patch_submission_review(
    submission_id: UUID, payload: ReviewPatch, actor: Actor, db: Database, today: Today
) -> Review:
    """Изменить проверку и отметить её как ручную."""
    return await reviews.patch_review(submission_id, payload, actor, db, today)
