"""Добавить пример курса, задание и запись студента в пустую учебную БД."""

import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

from generated.models import Assignment, Course, CourseStatus, Enrollment
from src.application.rules import now
from src.core.auth import Principal
from src.core.config import get_settings
from src.db.database import SqlDatabase


async def seed() -> None:
    """Для примера взять преподавателя и студента из USERS."""
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("Укажите DATABASE_URL в .env и примените миграции")
    teachers = [uid for uid, user in settings.users.items() if user.role == "professor"]
    students = [uid for uid, user in settings.users.items() if user.role == "student"]
    if not teachers or not students:
        raise SystemExit(
            "Добавьте преподавателя и студента в USERS по примеру .env.example"
        )
    db = SqlDatabase(settings.database_url)
    stamp = now()
    today = datetime.now(settings.timezone).date()
    course = Course(
        id=uuid4(),
        teacher_id=teachers[0],
        title="Разработка API на Python",
        description="Асинхронная работа с базами данных и внешними сервисами.",
        status=CourseStatus.ACTIVE,
        created_at=stamp,
        updated_at=stamp,
    )
    task = Assignment(
        id=uuid4(),
        course_id=course.id,
        title="Запросы к SQLite",
        description="Сравните число запросов с ленивой и жадной загрузкой заданий.",
        attempts_limit=5,
        date_start=today,
        date_end=today + timedelta(days=14),
        materials_url=None,
        created_at=stamp,
        updated_at=stamp,
    )
    try:
        async with db() as uow:
            if await uow.courses.visible(Principal(sub=uuid4(), role="admin")):
                raise SystemExit(
                    "В базе уже есть курсы. Данные оставлены без изменений."
                )
        await db.seed(settings.users)
        async with db() as uow:
            await uow.courses.save(course)
            await uow.assignments.save(task)
            await uow.enrollments.add(
                Enrollment(
                    course_id=course.id,
                    student_id=students[0],
                    created_at=stamp,
                )
            )
    finally:
        await db.close()
    print(f"course_id={course.id}\nassignment_id={task.id}\nstudent_id={students[0]}")


if __name__ == "__main__":
    asyncio.run(seed())
