"""Доступ к данным внутри одной транзакции."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from generated.models import Assignment, Course, Enrollment, Review, Student, Submission
from src.core.auth import Principal
from src.core.config import UserSettings

type Scope = tuple[UUID, str, UUID]


@dataclass(frozen=True)
class Post:
    """Параметры запроса, по которым проверяем срок и распознаём повторы."""

    key: UUID
    today: date
    request_id: str


@dataclass(frozen=True)
class Replay:
    """Снимок ответа на POST до истечения срока ключа."""

    payload: str
    response: str
    expires: datetime


@dataclass(frozen=True)
class Event:
    """Задание на проверку с идентификатором исходного запроса."""

    submission_id: UUID
    request_id: str
    claimed_at: datetime | None = None


class Users(Protocol):  # pylint: disable=too-few-public-methods
    """Справочник пользователей."""

    async def get(self, user_id: UUID) -> UserSettings | None:
        """Найти пользователя по UUID."""


class Courses(Protocol):
    """Курсы с учётом прав доступа."""

    async def get(self, course_id: UUID) -> Course | None:
        """Получить курс."""

    async def save(self, course: Course) -> None:
        """Создать курс или обновить его поля."""

    async def delete(self, course_id: UUID) -> None:
        """Удалить пустой курс."""

    async def visible(self, actor: Principal) -> list[Course]:
        """Отобрать курсы пользователя."""

    async def has_dependents(self, course_id: UUID) -> bool:
        """Есть ли записи студентов или задания."""


class Enrollments(Protocol):
    """Записи студентов на курсы."""

    async def students(self, course_id: UUID) -> list[Student]:
        """Получить список студентов курса."""

    async def exists(self, course_id: UUID, student_id: UUID) -> bool:
        """Проверить запись студента на курс."""

    async def add(self, enrollment: Enrollment) -> None:
        """Добавить запись на курс."""

    async def remove(self, course_id: UUID, student_id: UUID) -> bool:
        """Удалить запись и сообщить, существовала ли она."""


class Assignments(Protocol):
    """Задания курсов."""

    async def get(self, assignment_id: UUID) -> Assignment | None:
        """Найти задание."""

    async def save(self, assignment: Assignment) -> None:
        """Создать или изменить задание."""

    async def delete(self, assignment_id: UUID) -> None:
        """Удалить задание без сдач."""

    async def visible(self, actor: Principal) -> list[Assignment]:
        """Выбрать задания с учётом прав на курсы."""


class Submissions(Protocol):
    """Решения и подсчёт попыток."""

    async def get(self, submission_id: UUID) -> Submission | None:
        """Найти сдачу вместе с идентификатором проверки."""

    async def save(self, submission: Submission) -> None:
        """Принять сдачу или обновить её статус."""

    async def attempts(self, assignment_id: UUID, student_id: UUID) -> int:
        """Сосчитать попытки студента."""

    async def max_attempts(self, assignment_id: UUID) -> int:
        """Найти максимум попыток среди студентов, по умолчанию ноль."""


class Reviews(Protocol):
    """Оценки по сдачам."""

    async def get(self, submission_id: UUID) -> Review | None:
        """Найти проверку по сдаче."""

    async def save(self, review: Review) -> None:
        """Записать отзыв и оценку."""


class Replays(Protocol):
    """Сохранённые ответы на POST."""

    async def find(self, scope: Scope, at: datetime) -> Replay | None:
        """Найти ответ, пока действует ключ."""

    async def save(self, scope: Scope, replay: Replay) -> None:
        """Запомнить исходное тело и результат."""


class Outbox(Protocol):
    """События проверки, записанные вместе со сдачей."""

    async def save(self, event: Event) -> None:
        """Добавить событие или обновить время начала обработки."""

    async def get(self, submission_id: UUID) -> Event | None:
        """Найти событие для сдачи."""

    async def pending(self, before: datetime) -> list[UUID]:
        """Выбрать новые события и те, обработка которых прервалась."""

    async def remove(self, submission_id: UUID) -> None:
        """Убрать обработанное событие."""


@dataclass(frozen=True)
class Receipt:
    """Подтверждение обработки конкретного уведомления."""

    event_id: UUID
    submission_id: UUID
    digest: str
    received_at: datetime


class Inbox(Protocol):
    """Защита от повторной обработки входящих событий."""

    async def get(self, event_id: UUID) -> Receipt | None:
        """Найти уже принятое событие."""

    async def add(self, receipt: Receipt) -> None:
        """Сохранить подтверждение в транзакции с результатом."""


@dataclass
class Repositories:
    """Один набор репозиториев на транзакцию."""

    users: Users
    courses: Courses
    enrollments: Enrollments
    assignments: Assignments
    submissions: Submissions
    reviews: Reviews
    replays: Replays
    outbox: Outbox
    inbox: Inbox


class UnitOfWork(Protocol):  # pylint: disable=too-few-public-methods
    """При выходе сохранить все изменения либо отменить их при исключении."""

    def __call__(self) -> AbstractAsyncContextManager[Repositories]: ...
