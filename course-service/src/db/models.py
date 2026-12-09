"""Таблицы сервиса курсов."""

# pylint: disable=too-few-public-methods
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    TypeDecorator,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# pylint: disable-next=abstract-method,too-many-ancestors
class UtcTime(TypeDecorator[datetime]):
    """SQLite теряет часовой пояс, поэтому в базе храним только UTC."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Укажите часовой пояс")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(AsyncAttrs, DeclarativeBase):
    """Общие метаданные ORM и миграций."""

    type_annotation_map = {datetime: UtcTime()}


# Pylint не видит параметризацию Mapped в типах SQLAlchemy.
# pylint: disable=unsubscriptable-object
class User(Base):
    """Справочник преподавателей и студентов."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    full_name: Mapped[str] = mapped_column(String(255))


class Course(Base):
    """Курс преподавателя."""

    __tablename__ = "courses"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    teacher_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]

    assignments: Mapped[list[Assignment]] = relationship(passive_deletes=True)


class Assignment(Base):
    """Условия и сроки сдачи задания."""

    __tablename__ = "assignments"
    __table_args__ = (
        CheckConstraint("date_start <= date_end", name="ck_assignment_dates"),
        CheckConstraint("attempts_limit BETWEEN 3 AND 10", name="ck_attempts_limit"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    course_id: Mapped[UUID] = mapped_column(ForeignKey("courses.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    attempts_limit: Mapped[int]
    date_start: Mapped[date]
    date_end: Mapped[date]
    materials_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class Enrollment(Base):
    """На курс можно записаться только один раз."""

    __tablename__ = "enrollments"

    course_id: Mapped[UUID] = mapped_column(ForeignKey("courses.id"), primary_key=True)
    student_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    created_at: Mapped[datetime]


class Submission(Base):
    """Попытка студента и её текущее состояние."""

    __tablename__ = "submissions"
    __table_args__ = (Index("ix_submission_attempts", "assignment_id", "student_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    assignment_id: Mapped[UUID] = mapped_column(ForeignKey("assignments.id"))
    student_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    repository_url: Mapped[str] = mapped_column(Text)
    submitted_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(16))
    artifacts_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]

    review: Mapped[Review | None] = relationship(lazy="raise")

    @property
    def review_id(self) -> UUID | None:
        """Прочитать идентификатор проверки без дублирования внешнего ключа."""
        return self.review.id if self.review is not None else None


class Review(Base):
    """Одна ручная или автоматическая проверка на сдачу."""

    __tablename__ = "reviews"
    __table_args__ = (CheckConstraint("mark BETWEEN 0 AND 10", name="ck_mark"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), unique=True
    )
    type: Mapped[str] = mapped_column(String(16))
    feedback: Mapped[str] = mapped_column(Text)
    mark: Mapped[float]
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class Replay(Base):
    """Ответ на повторный POST от того же пользователя с тем же ключом."""

    __tablename__ = "replays"

    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    operation: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[UUID] = mapped_column(primary_key=True)
    payload: Mapped[str] = mapped_column(Text)
    response: Mapped[str] = mapped_column(Text)
    expires: Mapped[datetime] = mapped_column(index=True)


class Outbox(Base):
    """Сдачи, для которых сервис ещё не получил результат проверки."""

    __tablename__ = "outbox"

    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), primary_key=True
    )
    request_id: Mapped[str] = mapped_column(String(36))
    claimed_at: Mapped[datetime | None]


class Inbox(Base):
    """Для каждой сдачи принимаем одно итоговое уведомление."""

    __tablename__ = "inbox"

    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), unique=True
    )
    digest: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime]
