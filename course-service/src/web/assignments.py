"""Операции с заданиями."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from generated.models import (
    Assignment,
    AssignmentCreate,
    AssignmentPatch,
    AssignmentsPage,
)
from src.application import assignments
from src.application.queries import AssignmentsQuery
from src.web.api import (
    API_ERRORS,
    CONFLICT,
    CREATED,
    NOT_FOUND,
    Actor,
    Database,
    IdempotencyKey,
    created,
)

router = APIRouter(
    prefix="/api/v1/assignments", tags=["Assignments"], responses=API_ERRORS
)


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
    assignment = await assignments.create_assignment(payload, key, actor, db)
    return created(assignment, f"/api/v1/assignments/{assignment.id}")


@router.get("")
async def list_assignments(
    query: Annotated[AssignmentsQuery, Query()], actor: Actor, db: Database
) -> AssignmentsPage:
    """Вернуть доступные задания."""
    return await assignments.list_assignments(query, actor, db)


@router.get("/{assignment_id}", responses=NOT_FOUND)
async def get_assignment(assignment_id: UUID, actor: Actor, db: Database) -> Assignment:
    """Вернуть задание."""
    return await assignments.get_assignment(assignment_id, actor, db)


@router.patch("/{assignment_id}", responses=NOT_FOUND | CONFLICT)
async def patch_assignment(
    assignment_id: UUID, payload: AssignmentPatch, actor: Actor, db: Database
) -> Assignment:
    """Изменить поля задания."""
    return await assignments.patch_assignment(assignment_id, payload, actor, db)


@router.delete("/{assignment_id}", status_code=204, responses=NOT_FOUND | CONFLICT)
async def delete_assignment(assignment_id: UUID, actor: Actor, db: Database) -> None:
    """Удалить задание без сдач."""
    await assignments.delete_assignment(assignment_id, actor, db)
