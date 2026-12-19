"""доступ к данным внутри одной транзакции"""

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
    """параметры запроса, по которым проверяем срок и распознаём повторы"""

    key: UUID
    today: date
    request_id: str


@dataclass(frozen=True)
class Replay:
    """снимок ответа на POST до истечения срока ключа"""

    payload: str
    response: str
    expires: datetime


@dataclass(frozen=True)
class Event:
    """задание на проверку с идентификатором исходного запроса"""

    submission_id: UUID
    request_id: str
    claimed_at: datetime | None = None

    def pending(self, before: datetime) -> bool:
        return self.claimed_at is None or self.claimed_at < before


class Users(Protocol):  # pylint: disable=too-few-public-methods
    """справочник пользователей"""

    async def get(self, user_id: UUID) -> UserSettings | None: ...


class Courses(Protocol):
    """курсы с учётом прав доступа"""

    async def get(self, course_id: UUID) -> Course | None: ...

    async def save(self, course: Course) -> None: ...

    async def delete(self, course_id: UUID) -> None: ...

    async def visible(self, actor: Principal) -> list[Course]: ...

    async def has_dependents(self, course_id: UUID) -> bool: ...


class Enrollments(Protocol):
    """записи студентов на курсы"""

    async def students(self, course_id: UUID) -> list[Student]: ...

    async def exists(self, course_id: UUID, student_id: UUID) -> bool: ...

    async def add(self, enrollment: Enrollment) -> None: ...

    async def remove(self, course_id: UUID, student_id: UUID) -> bool: ...


class Assignments(Protocol):
    """задания курсов"""

    async def get(self, assignment_id: UUID) -> Assignment | None: ...

    async def save(self, assignment: Assignment) -> None: ...

    async def delete(self, assignment_id: UUID) -> None: ...

    async def visible(self, actor: Principal) -> list[Assignment]: ...


class Submissions(Protocol):
    """решения и подсчёт попыток"""

    async def get(self, submission_id: UUID) -> Submission | None: ...

    async def save(self, submission: Submission) -> None: ...

    async def attempts(self, assignment_id: UUID, student_id: UUID) -> int: ...

    async def max_attempts(self, assignment_id: UUID) -> int: ...


class Reviews(Protocol):
    """оценки по сдачам"""

    async def get(self, submission_id: UUID) -> Review | None: ...

    async def save(self, review: Review) -> None: ...


class Replays(Protocol):
    """сохранённые ответы на POST"""

    async def find(self, scope: Scope, at: datetime) -> Replay | None: ...

    async def save(self, scope: Scope, replay: Replay) -> None: ...


class Outbox(Protocol):
    """события проверки, записанные вместе со сдачей"""

    async def save(self, event: Event) -> None: ...

    async def get(self, submission_id: UUID) -> Event | None: ...

    async def pending(self, before: datetime) -> list[UUID]: ...

    async def remove(self, submission_id: UUID) -> None: ...


@dataclass(frozen=True)
class Receipt:
    """подтверждение обработки конкретного уведомления"""

    event_id: UUID
    submission_id: UUID
    digest: str
    received_at: datetime


class Inbox(Protocol):
    """защита от повторной обработки входящих событий"""

    async def get(self, event_id: UUID) -> Receipt | None: ...

    async def add(self, receipt: Receipt) -> None: ...


@dataclass
class Repositories:
    """один набор репозиториев на транзакцию"""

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
    """при выходе сохранить все изменения либо отменить их при исключении"""

    def __call__(self) -> AbstractAsyncContextManager[Repositories]: ...
