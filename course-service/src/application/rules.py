"""Права доступа и повторные запросы."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import BaseModel

from generated.models import Assignment, Course, CourseStatus, Submission
from src.application.ports import Replay, Repositories, Scope
from src.core.auth import Principal
from src.core.config import Role, UserSettings
from src.core.errors import ApiError, conflict, forbidden, invalid


def now() -> datetime:
    """Время записи в UTC."""
    return datetime.now(UTC)


async def user_for(uow: Repositories, user_id: UUID, role: Role) -> UserSettings:
    """Проверить роль пользователя при назначении на курс."""
    user = await uow.users.get(user_id)
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "Пользователь не найден")
    if user.role != role:
        raise invalid("У пользователя неподходящая роль")
    return user


async def course_for(uow: Repositories, course_id: UUID, actor: Principal) -> Course:
    """Ограничить доступ преподавателя своими курсами, студента его записями."""
    course = await uow.courses.get(course_id)
    if course is None:
        raise ApiError(404, "COURSE_NOT_FOUND", "Курс не найден")
    if actor.role == "professor" and actor.sub != course.teacher_id:
        raise forbidden()
    if actor.role == "student" and (
        course.status == CourseStatus.DRAFT
        or not await uow.enrollments.exists(course_id, actor.sub)
    ):
        raise forbidden()
    return course


async def assignment_for(
    uow: Repositories, assignment_id: UUID, actor: Principal
) -> Assignment:
    """Проверить доступ к курсу задания."""
    assignment = await uow.assignments.get(assignment_id)
    if assignment is None:
        raise ApiError(404, "ASSIGNMENT_NOT_FOUND", "Задание не найдено")
    await course_for(uow, assignment.course_id, actor)
    return assignment


async def submission_for(
    uow: Repositories, submission_id: UUID, actor: Principal
) -> Submission:
    """Проверить автора сдачи или преподавателя курса."""
    submission = await uow.submissions.get(submission_id)
    if submission is None:
        raise ApiError(404, "SUBMISSION_NOT_FOUND", "Сдача не найдена")
    if actor.role == "student" and submission.student_id != actor.sub:
        raise forbidden()
    if actor.role == "professor":
        await assignment_for(uow, submission.assignment_id, actor)
    return submission


async def once[T: BaseModel](
    uow: Repositories,
    scope: Scope,
    payload: str,
    model: type[T],
    create: Callable[[], Awaitable[T]],
) -> tuple[T, bool]:
    """При повторе POST вернуть первоначальный ответ, даже если запись изменилась."""
    stamp = now()
    replay = await uow.replays.find(scope, stamp)
    if replay is not None:
        if replay.payload != payload:
            raise conflict(
                "IDEMPOTENCY_KEY_CONFLICT", "Ключ уже использован с другими данными"
            )
        return model.model_validate_json(replay.response), False
    value = await create()
    await uow.replays.save(
        scope, Replay(payload, value.model_dump_json(), stamp + timedelta(days=1))
    )
    return value, True
