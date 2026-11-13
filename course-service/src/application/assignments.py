"""Задания, сроки и лимиты попыток."""

from datetime import date
from uuid import UUID, uuid4

from generated.models import (
    Assignment,
    AssignmentCreate,
    AssignmentPatch,
    AssignmentsPage,
)
from src.application.ports import UnitOfWork
from src.application.queries import (
    AssignmentsQuery,
    patch_fields,
    sort_by,
    validate_url,
)
from src.application.rules import assignment_for, course_for, now, once
from src.core.auth import Principal
from src.core.errors import conflict, invalid


def check_dates(start: date, end: date) -> None:
    """Проверить сроки. На сдачу можно отвести один день."""
    if end < start:
        raise invalid("Дата окончания не может быть раньше даты начала")


async def create_assignment(
    payload: AssignmentCreate, key: UUID, actor: Principal, db: UnitOfWork
) -> Assignment:
    """Добавить задание в курс."""
    actor.require("admin", "professor")
    check_dates(payload.date_start, payload.date_end)
    validate_url(payload.materials_url)
    async with db() as uow:
        await course_for(uow, payload.course_id, actor)

        async def create() -> Assignment:
            stamp = now()
            assignment = Assignment(
                id=uuid4(), created_at=stamp, updated_at=stamp, **payload.model_dump()
            )
            await uow.assignments.save(assignment)
            return assignment

        assignment, _ = await once(
            uow,
            (actor.sub, "create_assignment", key),
            payload.model_dump_json(exclude_unset=True),
            Assignment,
            create,
        )
        return assignment


async def list_assignments(
    query: AssignmentsQuery, actor: Principal, db: UnitOfWork
) -> AssignmentsPage:
    """Выбрать задания из доступных курсов."""
    async with db() as uow:
        items = [
            assignment
            for assignment in await uow.assignments.visible(actor)
            if query.course_id is None or assignment.course_id == query.course_id
        ]
    sort_by(items, query.sort)
    data, pagination = query.page(items)
    return AssignmentsPage(data=data, pagination=pagination)


async def get_assignment(
    assignment_id: UUID, actor: Principal, db: UnitOfWork
) -> Assignment:
    """Получить задание с учётом прав на курс."""
    async with db() as uow:
        return await assignment_for(uow, assignment_id, actor)


async def patch_assignment(
    assignment_id: UUID, payload: AssignmentPatch, actor: Principal, db: UnitOfWork
) -> Assignment:
    """Проверить новые сроки и лимит попыток перед изменением задания."""
    actor.require("admin", "professor")
    changes = patch_fields(payload, "materials_url")
    validate_url(payload.materials_url)
    async with db() as uow:
        assignment = await assignment_for(uow, assignment_id, actor)
        updated = assignment.model_copy(update={**changes, "updated_at": now()})
        check_dates(updated.date_start, updated.date_end)
        if updated.attempts_limit < assignment.attempts_limit:
            used = await uow.submissions.max_attempts(assignment_id)
            if used > updated.attempts_limit:
                raise conflict(
                    "ATTEMPTS_LIMIT_TOO_LOW",
                    "Новый лимит меньше числа использованных попыток",
                )
        await uow.assignments.save(updated)
        return updated


async def delete_assignment(
    assignment_id: UUID, actor: Principal, db: UnitOfWork
) -> None:
    """Удалить задание, если никто не отправлял решение."""
    actor.require("admin", "professor")
    async with db() as uow:
        await assignment_for(uow, assignment_id, actor)
        if await uow.submissions.max_attempts(assignment_id):
            raise conflict("ASSIGNMENT_HAS_SUBMISSIONS", "У задания есть сдачи")
        await uow.assignments.delete(assignment_id)
