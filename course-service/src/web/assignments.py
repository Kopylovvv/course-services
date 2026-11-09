"""Операции с заданиями."""

from datetime import date
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from generated.models import (
    Assignment,
    AssignmentCreate,
    AssignmentPatch,
    AssignmentsPage,
)
from src.core.errors import conflict, invalid
from src.core.store import now
from src.web.api import (
    API_ERRORS,
    CONFLICT,
    CREATED,
    NOT_FOUND,
    Actor,
    AssignmentsQuery,
    Database,
    IdempotencyKey,
    created,
    patch_fields,
    sort_by,
    validate_url,
)

router = APIRouter(
    prefix="/api/v1/assignments", tags=["Assignments"], responses=API_ERRORS
)


def check_dates(start: date, end: date) -> None:
    """Проверить порядок дат."""
    if end < start:
        raise invalid("Дата окончания не может быть раньше даты начала")


@router.post(
    "",
    status_code=201,
    response_model=Assignment,
    responses=NOT_FOUND | CONFLICT | CREATED,
)
async def create_assignment(
    payload: AssignmentCreate,
    key: IdempotencyKey,
    actor: Actor,
    db: Database,
) -> JSONResponse:
    """Создать задание курса."""
    actor.require("admin", "professor")
    check_dates(payload.date_start, payload.date_end)
    validate_url(payload.materials_url)

    def create() -> Assignment:
        stamp = now()
        assignment = Assignment(
            id=uuid4(), created_at=stamp, updated_at=stamp, **payload.model_dump()
        )
        db.assignments[assignment.id] = assignment
        return assignment

    async with db.lock:
        db.course(payload.course_id, actor)
        assignment, _ = db.once(
            (actor.sub, "create_assignment", key),
            payload.model_dump_json(exclude_unset=True),
            create,
        )
    return created(assignment, f"/api/v1/assignments/{assignment.id}")


@router.get("")
async def list_assignments(
    query: Annotated[AssignmentsQuery, Query()], actor: Actor, db: Database
) -> AssignmentsPage:
    """Вернуть доступные задания."""
    async with db.lock:
        items = [
            assignment
            for assignment in db.assignments.values()
            if (query.course_id is None or query.course_id == assignment.course_id)
            and db.can_read_course(db.courses[assignment.course_id], actor)
        ]
    sort_by(items, query.sort)
    data, pagination = query.page(items)
    return AssignmentsPage(data=data, pagination=pagination)


@router.get("/{assignment_id}", responses=NOT_FOUND)
async def get_assignment(assignment_id: UUID, actor: Actor, db: Database) -> Assignment:
    """Вернуть задание."""
    async with db.lock:
        return db.assignment(assignment_id, actor)


@router.patch("/{assignment_id}", responses=NOT_FOUND | CONFLICT)
async def patch_assignment(
    assignment_id: UUID, payload: AssignmentPatch, actor: Actor, db: Database
) -> Assignment:
    """Изменить поля задания."""
    actor.require("admin", "professor")
    changes = patch_fields(payload, "materials_url")
    validate_url(payload.materials_url)
    async with db.lock:
        assignment = db.assignment(assignment_id, actor)
        updated = assignment.model_copy(update={**changes, "updated_at": now()})
        check_dates(updated.date_start, updated.date_end)
        if updated.attempts_limit < assignment.attempts_limit:
            attempts: dict[UUID, int] = {}
            for submission in db.submissions.values():
                if submission.assignment_id == assignment_id:
                    count = attempts.get(submission.student_id, 0) + 1
                    if count > updated.attempts_limit:
                        raise conflict(
                            "ATTEMPTS_LIMIT_TOO_LOW",
                            "Новый лимит меньше числа использованных попыток",
                        )
                    attempts[submission.student_id] = count
        db.assignments[assignment_id] = updated
        return updated


@router.delete("/{assignment_id}", status_code=204, responses=NOT_FOUND | CONFLICT)
async def delete_assignment(assignment_id: UUID, actor: Actor, db: Database) -> None:
    """Удалить задание без сдач."""
    actor.require("admin", "professor")
    async with db.lock:
        db.assignment(assignment_id, actor)
        if any(s.assignment_id == assignment_id for s in db.submissions.values()):
            raise conflict("ASSIGNMENT_HAS_SUBMISSIONS", "У задания есть сдачи")
        del db.assignments[assignment_id]
