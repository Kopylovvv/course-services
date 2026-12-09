"""Транзакции в памяти для тестов и запуска без базы данных."""

from asyncio import Lock
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from generated.models import (
    Assignment,
    Course,
    CourseStatus,
    Enrollment,
    Review,
    Role,
    Student,
    Submission,
)
from src.application.ports import Event, Receipt, Replay, Repositories, Scope
from src.core.auth import Principal
from src.core.config import UserSettings


@dataclass
class Tables:
    """Данные одного экземпляра приложения."""

    users: dict[UUID, UserSettings]
    courses: dict[UUID, Course] = field(default_factory=dict)
    assignments: dict[UUID, Assignment] = field(default_factory=dict)
    enrollments: dict[tuple[UUID, UUID], Enrollment] = field(default_factory=dict)
    submissions: dict[UUID, Submission] = field(default_factory=dict)
    reviews: dict[UUID, Review] = field(default_factory=dict)
    replays: dict[Scope, Replay] = field(default_factory=dict)
    outbox: dict[UUID, Event] = field(default_factory=dict)
    inbox: dict[UUID, Receipt] = field(default_factory=dict)

    def visible(self, course: Course, actor: Principal) -> bool:
        """Отобрать курсы по преподавателю или записи студента."""
        if actor.role == "admin":
            return True
        if actor.role == "professor":
            return actor.sub == course.teacher_id
        return (
            course.status != CourseStatus.DRAFT
            and (course.id, actor.sub) in self.enrollments
        )


@dataclass
class Users:
    """Локальный справочник пользователей."""

    data: Tables

    async def get(self, user_id: UUID) -> UserSettings | None:
        """Найти пользователя по UUID."""
        return self.data.users.get(user_id)


@dataclass
class Courses:
    """Курсы и связанные записи."""

    data: Tables

    async def get(self, course_id: UUID) -> Course | None:
        """Найти курс."""
        return self.data.courses.get(course_id)

    async def save(self, course: Course) -> None:
        """Записать курс."""
        self.data.courses[course.id] = course

    async def delete(self, course_id: UUID) -> None:
        """Удалить курс."""
        del self.data.courses[course_id]

    async def visible(self, actor: Principal) -> list[Course]:
        """Отобрать доступные курсы."""
        return [c for c in self.data.courses.values() if self.data.visible(c, actor)]

    async def has_dependents(self, course_id: UUID) -> bool:
        """Есть ли у курса задания или студенты."""
        return any(
            a.course_id == course_id for a in self.data.assignments.values()
        ) or any(cid == course_id for cid, _ in self.data.enrollments)


@dataclass
class Enrollments:
    """Связи студентов с курсами."""

    data: Tables

    async def students(self, course_id: UUID) -> list[Student]:
        """Получить имена записанных студентов."""
        return [
            Student(id=sid, full_name=self.data.users[sid].full_name, role=Role.student)
            for cid, sid in self.data.enrollments
            if cid == course_id
        ]

    async def exists(self, course_id: UUID, student_id: UUID) -> bool:
        """Проверить запись на курс."""
        return (course_id, student_id) in self.data.enrollments

    async def add(self, enrollment: Enrollment) -> None:
        """Записать студента."""
        self.data.enrollments[enrollment.course_id, enrollment.student_id] = enrollment

    async def remove(self, course_id: UUID, student_id: UUID) -> bool:
        """Вернуть, была ли запись до удаления."""
        return self.data.enrollments.pop((course_id, student_id), None) is not None


@dataclass
class Assignments:
    """Задания доступных курсов."""

    data: Tables

    async def get(self, assignment_id: UUID) -> Assignment | None:
        """Найти задание."""
        return self.data.assignments.get(assignment_id)

    async def save(self, assignment: Assignment) -> None:
        """Записать задание."""
        self.data.assignments[assignment.id] = assignment

    async def delete(self, assignment_id: UUID) -> None:
        """Удалить задание."""
        del self.data.assignments[assignment_id]

    async def visible(self, actor: Principal) -> list[Assignment]:
        """Отобрать задания по правам на курсы."""
        return [
            a
            for a in self.data.assignments.values()
            if self.data.visible(self.data.courses[a.course_id], actor)
        ]


@dataclass
class Submissions:
    """Попытки сдачи заданий."""

    data: Tables

    async def get(self, submission_id: UUID) -> Submission | None:
        """Найти сдачу."""
        return self.data.submissions.get(submission_id)

    async def save(self, submission: Submission) -> None:
        """Записать сдачу."""
        self.data.submissions[submission.id] = submission

    async def attempts(self, assignment_id: UUID, student_id: UUID) -> int:
        """Посчитать попытки студента."""
        return sum(
            s.assignment_id == assignment_id and s.student_id == student_id
            for s in self.data.submissions.values()
        )

    async def max_attempts(self, assignment_id: UUID) -> int:
        """Найти наибольшее число попыток у одного студента."""
        counts = Counter(
            s.student_id
            for s in self.data.submissions.values()
            if s.assignment_id == assignment_id
        )
        return max(counts.values(), default=0)


@dataclass
class Reviews:
    """Одна проверка на сдачу."""

    data: Tables

    async def get(self, submission_id: UUID) -> Review | None:
        """Найти отзыв по сдаче."""
        return self.data.reviews.get(submission_id)

    async def save(self, review: Review) -> None:
        """Сохранить отзыв."""
        self.data.reviews[review.submission_id] = review


@dataclass
class Replays:
    """Ответы на POST с ограниченным сроком хранения."""

    data: Tables

    async def find(self, scope: Scope, at: datetime) -> Replay | None:
        """Удалить просроченные ключи и найти ответ."""
        self.data.replays = {
            k: item for k, item in self.data.replays.items() if item.expires > at
        }
        return self.data.replays.get(scope)

    async def save(self, scope: Scope, replay: Replay) -> None:
        """Запомнить результат POST."""
        self.data.replays[scope] = replay


@dataclass
class Outbox:
    """Очередь запросов на проверку."""

    data: Tables

    async def save(self, event: Event) -> None:
        """Поставить событие в очередь или отметить начало обработки."""
        self.data.outbox[event.submission_id] = event

    async def get(self, submission_id: UUID) -> Event | None:
        """Найти событие по сдаче."""
        return self.data.outbox.get(submission_id)

    async def pending(self, before: datetime) -> list[UUID]:
        """Найти новые и прерванные проверки."""
        return [
            k
            for k, e in self.data.outbox.items()
            if e.claimed_at is None or e.claimed_at < before
        ]

    async def remove(self, submission_id: UUID) -> None:
        """Убрать обработанное событие."""
        self.data.outbox.pop(submission_id, None)


@dataclass
class Inbox:
    """Обработанные уведомления текущего процесса."""

    data: Tables

    async def get(self, event_id: UUID) -> Receipt | None:
        """Проверить, был ли принят идентификатор события."""
        return self.data.inbox.get(event_id)

    async def add(self, receipt: Receipt) -> None:
        """Запомнить событие после обновления сдачи."""
        self.data.inbox[receipt.event_id] = receipt


class MemoryDatabase:  # pylint: disable=too-few-public-methods
    """Менять копию данных и подменять оригинал только при успешном выходе."""

    def __init__(self, users: dict[UUID, UserSettings]) -> None:
        self.tables = Tables(users)
        self.lock = Lock()

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[Repositories]:
        async with self.lock:
            data = deepcopy(self.tables)
            yield Repositories(
                Users(data),
                Courses(data),
                Enrollments(data),
                Assignments(data),
                Submissions(data),
                Reviews(data),
                Replays(data),
                Outbox(data),
                Inbox(data),
            )
            self.tables = data
