"""Репозитории справочника, курсов и заданий."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import ColumnElement, delete, exists, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from generated.models import Assignment, Course, CourseStatus, Enrollment, Student
from src.core.auth import Principal
from src.core.config import UserSettings
from src.db import models as db


def visible_course(actor: Principal) -> ColumnElement[bool]:
    """Одинаковое ограничение для списков курсов и заданий."""
    if actor.role == "admin":
        return true()
    if actor.role == "professor":
        return db.Course.teacher_id == actor.sub
    enrolled = exists().where(
        db.Enrollment.course_id == db.Course.id, db.Enrollment.student_id == actor.sub
    )
    return (db.Course.status != CourseStatus.DRAFT) & enrolled


@dataclass
class Users:
    """Роли и имена пользователей."""

    session: AsyncSession

    async def get(self, user_id: UUID) -> UserSettings | None:
        """Найти запись пользователя по UUID."""
        row = await self.session.get(db.User, user_id)
        if row is None:
            return None
        return UserSettings.model_validate(row, from_attributes=True)


@dataclass
class Courses:
    """Курсы и проверка связанных записей."""

    session: AsyncSession

    async def get(self, course_id: UUID) -> Course | None:
        """Получить курс по UUID."""
        row = await self.session.get(db.Course, course_id)
        return Course.model_validate(row, from_attributes=True) if row else None

    async def save(self, course: Course) -> None:
        """Добавить курс или обновить его по UUID."""
        row = db.Course(**course.model_dump())
        await self.session.merge(row)

    async def delete(self, course_id: UUID) -> None:
        """Удалить курс, если у него не осталось связей."""
        query = delete(db.Course).where(db.Course.id == course_id)
        await self.session.execute(query)

    async def visible(self, actor: Principal) -> list[Course]:
        """Выбрать доступные пользователю курсы."""
        rows = await self.session.scalars(
            select(db.Course).where(visible_course(actor))
        )
        return [Course.model_validate(row, from_attributes=True) for row in rows]

    async def has_dependents(self, course_id: UUID) -> bool:
        """Найти хотя бы одно задание или зачисление."""
        assignments = exists().where(db.Assignment.course_id == course_id)
        students = exists().where(db.Enrollment.course_id == course_id)
        return bool(await self.session.scalar(select(or_(assignments, students))))


@dataclass
class Enrollments:
    """Зачисления на курс."""

    session: AsyncSession

    async def students(self, course_id: UUID) -> list[Student]:
        """Прочитать имена всех зачисленных одним запросом."""
        query = (
            select(db.User)
            .join(db.Enrollment)
            .where(db.Enrollment.course_id == course_id)
        )
        rows = await self.session.scalars(query)
        return [Student.model_validate(row, from_attributes=True) for row in rows]

    async def exists(self, course_id: UUID, student_id: UUID) -> bool:
        """Проверить запись по составному ключу."""
        pair = (course_id, student_id)
        return await self.session.get(db.Enrollment, pair) is not None

    async def add(self, enrollment: Enrollment) -> None:
        """Зафиксировать зачисление и проверить уникальность пары."""
        self.session.add(db.Enrollment(**enrollment.model_dump()))
        await self.session.flush()

    async def remove(self, course_id: UUID, student_id: UUID) -> bool:
        """Вернуть признак удаления существующей записи."""
        query = delete(db.Enrollment).where(
            db.Enrollment.course_id == course_id, db.Enrollment.student_id == student_id
        )
        return (
            await self.session.scalar(query.returning(db.Enrollment.student_id))
            is not None
        )


@dataclass
class Assignments:
    """Задания доступных курсов."""

    session: AsyncSession

    async def get(self, assignment_id: UUID) -> Assignment | None:
        """Найти задание по UUID."""
        row = await self.session.get(db.Assignment, assignment_id)
        return Assignment.model_validate(row, from_attributes=True) if row else None

    async def save(self, assignment: Assignment) -> None:
        """Записать ссылку в текстовом представлении."""
        fields = assignment.model_dump()
        if assignment.materials_url is not None:
            fields["materials_url"] = str(assignment.materials_url)
        await self.session.merge(db.Assignment(**fields))

    async def delete(self, assignment_id: UUID) -> None:
        """Удалить задание без сдач."""
        query = delete(db.Assignment).where(db.Assignment.id == assignment_id)
        await self.session.execute(query)

    async def visible(self, actor: Principal) -> list[Assignment]:
        """Отфильтровать задания по курсам без запроса на каждое задание."""
        query = select(db.Assignment).join(db.Course).where(visible_course(actor))
        rows = await self.session.scalars(query)
        return [Assignment.model_validate(row, from_attributes=True) for row in rows]
