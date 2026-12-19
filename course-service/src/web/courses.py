"""курсы и запись студентов"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response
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
    RedisResources,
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
    cache: RedisResources,
) -> JSONResponse:
    """создать курс"""
    course = await courses.create_course(payload, key, actor, db)
    if cache is not None:
        await cache.invalidate_catalog()
    return created(course, f"/api/v1/courses/{course.id}")


@router.get(
    "", responses={200: {"headers": {"X-Cache": {"schema": {"type": "string"}}}}}
)
async def list_courses(
    query: Annotated[CoursesQuery, Query()],
    actor: Actor,
    db: Database,
    cache: RedisResources,
    response: Response,
) -> CoursesPage:
    """вернуть доступные курсы с кешем для общего каталога администратора"""
    if cache is None or actor.role != "admin":
        response.headers["X-Cache"] = "BYPASS"
        return await courses.list_courses(query, actor, db)
    page, status = await cache.catalog(
        query, lambda: courses.list_courses(query, actor, db)
    )
    response.headers["X-Cache"] = status
    return page


@router.get("/{course_id}", responses=NOT_FOUND)
async def get_course(course_id: UUID, actor: Actor, db: Database) -> Course:
    """вернуть курс"""
    return await courses.get_course(course_id, actor, db)


@router.patch("/{course_id}", responses=NOT_FOUND)
async def patch_course(
    course_id: UUID,
    payload: CoursePatch,
    actor: Actor,
    db: Database,
    cache: RedisResources,
) -> Course:
    """изменить поля курса"""
    course = await courses.patch_course(course_id, payload, actor, db)
    if cache is not None:
        await cache.invalidate_catalog()
    return course


@router.delete("/{course_id}", status_code=204, responses=NOT_FOUND | CONFLICT)
async def delete_course(
    course_id: UUID, actor: Actor, db: Database, cache: RedisResources
) -> None:
    """удалить пустой курс"""
    await courses.delete_course(course_id, actor, db)
    if cache is not None:
        await cache.invalidate_catalog()


@router.get("/{course_id}/students", responses=NOT_FOUND)
async def list_course_students(
    course_id: UUID,
    query: Annotated[StudentsQuery, Query()],
    actor: Actor,
    db: Database,
) -> StudentsPage:
    """вернуть студентов курса"""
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
    """записать студента на курс"""
    enrollment = await courses.enroll_student(course_id, student_id, key, actor, db)
    return created(enrollment, f"/api/v1/courses/{course_id}/students/{student_id}")


@router.delete(
    "/{course_id}/students/{student_id}", status_code=204, responses=NOT_FOUND
)
async def unenroll_student(
    course_id: UUID, student_id: UUID, actor: Actor, db: Database
) -> None:
    """убрать студента из списка курса"""
    await courses.unenroll_student(course_id, student_id, actor, db)
