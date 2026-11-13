"""Курсы и запись студентов."""

from uuid import UUID, uuid4

from generated.models import (
    Course,
    CourseCreate,
    CoursePatch,
    CoursesPage,
    Enrollment,
    Sort4,
    StudentsPage,
)
from src.application.ports import UnitOfWork
from src.application.queries import CoursesQuery, StudentsQuery, patch_fields, sort_by
from src.application.rules import course_for, now, once, user_for
from src.core.auth import Principal
from src.core.errors import ApiError, conflict


async def create_course(
    payload: CourseCreate, key: UUID, actor: Principal, db: UnitOfWork
) -> Course:
    """Создать курс и назначить преподавателя."""
    actor.require("admin")
    async with db() as uow:

        async def create() -> Course:
            await user_for(uow, payload.teacher_id, "professor")
            stamp = now()
            course = Course(
                id=uuid4(), created_at=stamp, updated_at=stamp, **payload.model_dump()
            )
            await uow.courses.save(course)
            return course

        course, _ = await once(
            uow,
            (actor.sub, "create_course", key),
            payload.model_dump_json(exclude_unset=True),
            Course,
            create,
        )
        return course


async def list_courses(
    query: CoursesQuery, actor: Principal, db: UnitOfWork
) -> CoursesPage:
    """Отобрать доступные курсы по статусу и преподавателю."""
    async with db() as uow:
        items = [
            course
            for course in await uow.courses.visible(actor)
            if (query.status is None or course.status == query.status)
            and (query.teacher_id is None or course.teacher_id == query.teacher_id)
        ]
    sort_by(items, query.sort)
    data, pagination = query.page(items)
    return CoursesPage(data=data, pagination=pagination)


async def get_course(course_id: UUID, actor: Principal, db: UnitOfWork) -> Course:
    """Получить курс с учётом прав пользователя."""
    async with db() as uow:
        return await course_for(uow, course_id, actor)


async def patch_course(
    course_id: UUID, payload: CoursePatch, actor: Principal, db: UnitOfWork
) -> Course:
    """Изменить курс. Назначить другого преподавателя может только администратор."""
    actor.require("admin", "professor")
    changes = patch_fields(payload)
    async with db() as uow:
        course = await course_for(uow, course_id, actor)
        if "teacher_id" in changes:
            actor.require("admin")
            await user_for(uow, changes["teacher_id"], "professor")
        updated = course.model_copy(update={**changes, "updated_at": now()})
        await uow.courses.save(updated)
        return updated


async def delete_course(course_id: UUID, actor: Principal, db: UnitOfWork) -> None:
    """Удалить курс, если в нём нет заданий и студентов."""
    actor.require("admin")
    async with db() as uow:
        await course_for(uow, course_id, actor)
        if await uow.courses.has_dependents(course_id):
            raise conflict(
                "COURSE_NOT_EMPTY", "В курсе есть задания или записи студентов"
            )
        await uow.courses.delete(course_id)


async def list_course_students(
    course_id: UUID, query: StudentsQuery, actor: Principal, db: UnitOfWork
) -> StudentsPage:
    """Получить список студентов для администратора или преподавателя курса."""
    actor.require("admin", "professor")
    async with db() as uow:
        await course_for(uow, course_id, actor)
        items = await uow.enrollments.students(course_id)
    items.sort(key=lambda student: student.id, reverse=query.sort == Sort4.id_desc)
    data, pagination = query.page(items)
    return StudentsPage(data=data, pagination=pagination)


async def enroll_student(
    course_id: UUID, student_id: UUID, key: UUID, actor: Principal, db: UnitOfWork
) -> Enrollment:
    """Записать студента на курс один раз."""
    actor.require("admin")
    async with db() as uow:
        await course_for(uow, course_id, actor)

        async def create() -> Enrollment:
            await user_for(uow, student_id, "student")
            if await uow.enrollments.exists(course_id, student_id):
                raise conflict("STUDENT_ALREADY_ENROLLED", "Студент уже записан")
            enrollment = Enrollment(
                course_id=course_id, student_id=student_id, created_at=now()
            )
            await uow.enrollments.add(enrollment)
            return enrollment

        enrollment, _ = await once(
            uow,
            (actor.sub, "enroll_student", key),
            f"{course_id}/{student_id}",
            Enrollment,
            create,
        )
        return enrollment


async def unenroll_student(
    course_id: UUID, student_id: UUID, actor: Principal, db: UnitOfWork
) -> None:
    """Исключить студента из списка курса."""
    actor.require("admin")
    async with db() as uow:
        await course_for(uow, course_id, actor)
        if not await uow.enrollments.remove(course_id, student_id):
            raise ApiError(404, "ENROLLMENT_NOT_FOUND", "Студент не записан на курс")
