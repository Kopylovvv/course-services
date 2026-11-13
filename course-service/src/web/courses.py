"""Курсы и запись студентов."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from generated.models import (
    Course,
    CourseCreate,
    CoursePatch,
    CoursesPage,
    Enrollment,
    StudentsPage,
)
from src.application import courses
from src.application.queries import CoursesQuery, StudentsQuery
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

router = APIRouter(prefix="/api/v1/courses", tags=["Courses"], responses=API_ERRORS)


@router.post(
    "", status_code=201, response_model=Course, responses=NOT_FOUND | CONFLICT | CREATED
)
async def create_course(
    payload: CourseCreate,
    key: IdempotencyKey,
    actor: Actor,
    db: Database,
) -> JSONResponse:
    """Создать курс."""
    course = await courses.create_course(payload, key, actor, db)
    return created(course, f"/api/v1/courses/{course.id}")


@router.get("")
async def list_courses(
    query: Annotated[CoursesQuery, Query()], actor: Actor, db: Database
) -> CoursesPage:
    """Вернуть доступные курсы."""
    return await courses.list_courses(query, actor, db)


@router.get("/{course_id}", responses=NOT_FOUND)
async def get_course(course_id: UUID, actor: Actor, db: Database) -> Course:
    """Вернуть курс."""
    return await courses.get_course(course_id, actor, db)


@router.patch("/{course_id}", responses=NOT_FOUND)
async def patch_course(
    course_id: UUID, payload: CoursePatch, actor: Actor, db: Database
) -> Course:
    """Изменить поля курса."""
    return await courses.patch_course(course_id, payload, actor, db)


@router.delete("/{course_id}", status_code=204, responses=NOT_FOUND | CONFLICT)
async def delete_course(course_id: UUID, actor: Actor, db: Database) -> None:
    """Удалить пустой курс."""
    await courses.delete_course(course_id, actor, db)


@router.get("/{course_id}/students", responses=NOT_FOUND)
async def list_course_students(
    course_id: UUID,
    query: Annotated[StudentsQuery, Query()],
    actor: Actor,
    db: Database,
) -> StudentsPage:
    """Вернуть студентов курса."""
    return await courses.list_course_students(course_id, query, actor, db)


@router.post(
    "/{course_id}/students/{student_id}",
    status_code=201,
    response_model=Enrollment,
    responses=NOT_FOUND | CONFLICT | CREATED,
)
async def enroll_student(
    course_id: UUID,
    student_id: UUID,
    key: IdempotencyKey,
    actor: Actor,
    db: Database,
) -> JSONResponse:
    """Записать студента на курс."""
    enrollment = await courses.enroll_student(course_id, student_id, key, actor, db)
    return created(enrollment, f"/api/v1/courses/{course_id}/students/{student_id}")


@router.delete(
    "/{course_id}/students/{student_id}", status_code=204, responses=NOT_FOUND
)
async def unenroll_student(
    course_id: UUID, student_id: UUID, actor: Actor, db: Database
) -> None:
    """Убрать студента из списка курса."""
    await courses.unenroll_student(course_id, student_id, actor, db)
