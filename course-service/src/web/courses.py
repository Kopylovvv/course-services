"""Курсы и запись студентов."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from generated.models import (
    Course,
    CourseCreate,
    CoursePatch,
    CoursesPage,
    Enrollment,
    Role,
    Sort4,
    Student,
    StudentsPage,
)
from src.core.errors import ApiError, conflict
from src.core.store import now
from src.web.api import (
    API_ERRORS,
    CONFLICT,
    CREATED,
    NOT_FOUND,
    Actor,
    CoursesQuery,
    Database,
    IdempotencyKey,
    StudentsQuery,
    created,
    patch_fields,
    sort_by,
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
    actor.require("admin")

    def create() -> Course:
        db.user(payload.teacher_id, "professor")
        stamp = now()
        course = Course(
            id=uuid4(), created_at=stamp, updated_at=stamp, **payload.model_dump()
        )
        db.courses[course.id] = course
        return course

    async with db.lock:
        course, _ = db.once(
            (actor.sub, "create_course", key),
            payload.model_dump_json(exclude_unset=True),
            create,
        )
    return created(course, f"/api/v1/courses/{course.id}")


@router.get("")
async def list_courses(
    query: Annotated[CoursesQuery, Query()], actor: Actor, db: Database
) -> CoursesPage:
    """Вернуть доступные курсы."""
    async with db.lock:
        items = [
            course
            for course in db.courses.values()
            if db.can_read_course(course, actor)
            and (query.status is None or course.status == query.status)
            and (query.teacher_id is None or course.teacher_id == query.teacher_id)
        ]
    sort_by(items, query.sort)
    data, pagination = query.page(items)
    return CoursesPage(data=data, pagination=pagination)


@router.get("/{course_id}", responses=NOT_FOUND)
async def get_course(course_id: UUID, actor: Actor, db: Database) -> Course:
    """Вернуть курс."""
    async with db.lock:
        return db.course(course_id, actor)


@router.patch("/{course_id}", responses=NOT_FOUND)
async def patch_course(
    course_id: UUID, payload: CoursePatch, actor: Actor, db: Database
) -> Course:
    """Изменить поля курса."""
    actor.require("admin", "professor")
    changes = patch_fields(payload)
    async with db.lock:
        course = db.course(course_id, actor)
        if "teacher_id" in changes:
            actor.require("admin")
            db.user(changes["teacher_id"], "professor")
        updated = course.model_copy(update={**changes, "updated_at": now()})
        db.courses[course_id] = updated
        return updated


@router.delete("/{course_id}", status_code=204, responses=NOT_FOUND | CONFLICT)
async def delete_course(course_id: UUID, actor: Actor, db: Database) -> None:
    """Удалить пустой курс."""
    actor.require("admin")
    async with db.lock:
        db.course(course_id, actor)
        if any(a.course_id == course_id for a in db.assignments.values()) or any(
            cid == course_id for cid, _ in db.enrollments
        ):
            raise conflict(
                "COURSE_NOT_EMPTY", "В курсе есть задания или записи студентов"
            )
        del db.courses[course_id]


@router.get("/{course_id}/students", responses=NOT_FOUND)
async def list_course_students(
    course_id: UUID,
    query: Annotated[StudentsQuery, Query()],
    actor: Actor,
    db: Database,
) -> StudentsPage:
    """Вернуть студентов курса."""
    actor.require("admin", "professor")
    async with db.lock:
        db.course(course_id, actor)
        items = [
            Student(id=sid, full_name=db.users[sid].full_name, role=Role.student)
            for cid, sid in db.enrollments
            if cid == course_id
        ]
    items.sort(key=lambda student: student.id, reverse=query.sort == Sort4.id_desc)
    data, pagination = query.page(items)
    return StudentsPage(data=data, pagination=pagination)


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
    actor.require("admin")
    pair = (course_id, student_id)

    def create() -> Enrollment:
        db.user(student_id, "student")
        if pair in db.enrollments:
            raise conflict("STUDENT_ALREADY_ENROLLED", "Студент уже записан")
        enrollment = Enrollment(
            course_id=course_id, student_id=student_id, created_at=now()
        )
        db.enrollments[pair] = enrollment
        return enrollment

    async with db.lock:
        db.course(course_id, actor)
        enrollment, _ = db.once(
            (actor.sub, "enroll_student", key), f"{course_id}/{student_id}", create
        )
    return created(enrollment, f"/api/v1/courses/{course_id}/students/{student_id}")


@router.delete(
    "/{course_id}/students/{student_id}", status_code=204, responses=NOT_FOUND
)
async def unenroll_student(
    course_id: UUID, student_id: UUID, actor: Actor, db: Database
) -> None:
    """Убрать студента из списка курса."""
    actor.require("admin")
    async with db.lock:
        db.course(course_id, actor)
        if db.enrollments.pop((course_id, student_id), None) is None:
            raise ApiError(404, "ENROLLMENT_NOT_FOUND", "Студент не записан на курс")
