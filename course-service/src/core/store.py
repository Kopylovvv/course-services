"""Хранение данных курса в памяти процесса."""

from asyncio import Lock
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from time import monotonic
from typing import cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from generated.models import (
    Assignment,
    Course,
    CourseStatus,
    Enrollment,
    Review,
    ReviewCreate,
    ReviewType,
    Submission,
    SubmissionStatus,
)
from src.core.auth import Principal
from src.core.config import Role, UserSettings
from src.core.errors import ApiError, conflict, forbidden, invalid


def now() -> datetime:
    """Текущее время в UTC."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class Replay:
    """Результат POST до истечения ключа."""

    payload: str
    value: BaseModel
    expires: float


@dataclass
class Store:
    """Данные и блокировка для операций над несколькими записями."""

    users: dict[UUID, UserSettings]
    timezone: ZoneInfo
    lock: Lock = field(default_factory=Lock)
    courses: dict[UUID, Course] = field(default_factory=dict)
    assignments: dict[UUID, Assignment] = field(default_factory=dict)
    submissions: dict[UUID, Submission] = field(default_factory=dict)
    reviews: dict[UUID, Review] = field(default_factory=dict)
    enrollments: dict[tuple[UUID, UUID], Enrollment] = field(default_factory=dict)
    replays: dict[tuple[UUID, str, UUID], Replay] = field(default_factory=dict)

    def today(self) -> date:
        """Дата, по которой проверяются сроки задания."""
        return datetime.now(self.timezone).date()

    def user(self, user_id: UUID, role: Role) -> UserSettings:
        """Найти пользователя с нужной ролью."""
        user = self.users.get(user_id)
        if user is None:
            raise ApiError(404, "USER_NOT_FOUND", "Пользователь не найден")
        if user.role != role:
            raise invalid("У пользователя неподходящая роль")
        return user

    def can_read_course(self, course: Course, actor: Principal) -> bool:
        """Проверить видимость курса."""
        if actor.role == "admin":
            return True
        if actor.role == "professor":
            return actor.sub == course.teacher_id
        return (
            course.status != CourseStatus.DRAFT
            and (course.id, actor.sub) in self.enrollments
        )

    def course(self, course_id: UUID, actor: Principal) -> Course:
        """Получить доступный курс."""
        course = self.courses.get(course_id)
        if course is None:
            raise ApiError(404, "COURSE_NOT_FOUND", "Курс не найден")
        if not self.can_read_course(course, actor):
            raise forbidden()
        return course

    def assignment(self, assignment_id: UUID, actor: Principal) -> Assignment:
        """Получить задание доступного курса."""
        assignment = self.assignments.get(assignment_id)
        if assignment is None:
            raise ApiError(404, "ASSIGNMENT_NOT_FOUND", "Задание не найдено")
        self.course(assignment.course_id, actor)
        return assignment

    def submission(self, submission_id: UUID, actor: Principal) -> Submission:
        """Получить свою сдачу или сдачу своего курса."""
        submission = self.submissions.get(submission_id)
        if submission is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "Сдача не найдена")
        if actor.role == "student" and submission.student_id != actor.sub:
            raise forbidden()
        if actor.role == "professor":
            self.assignment(submission.assignment_id, actor)
        return submission

    def once[T: BaseModel](
        self,
        scope: tuple[UUID, str, UUID],
        payload: str,
        create: Callable[[], T],
    ) -> tuple[T, bool]:
        """Под блокировкой вернуть старый результат или выполнить POST."""
        tick = monotonic()
        for key in [key for key, item in self.replays.items() if item.expires <= tick]:
            del self.replays[key]
        replay = self.replays.get(scope)
        if replay is not None:
            if replay.payload != payload:
                raise conflict(
                    "IDEMPOTENCY_KEY_CONFLICT", "Ключ уже использован с другими данными"
                )
            return cast(T, replay.value), False
        value = create()
        self.replays[scope] = Replay(payload, value, tick + 24 * 60 * 60)
        return value, True

    def check_review_time(self, submission: Submission) -> None:
        """Проверить, можно ли выставлять оценку."""
        assignment = self.assignments[submission.assignment_id]
        if (
            self.today() <= assignment.date_end
            or submission.status != SubmissionStatus.COMPLETED
        ):
            raise conflict(
                "REVIEW_NOT_ALLOWED",
                "Дождитесь окончания срока сдачи и завершения обработки",
            )

    def review(self, submission: Submission) -> Review:
        """Получить существующую проверку."""
        if submission.review_id is None:
            raise ApiError(404, "REVIEW_NOT_FOUND", "Проверка не найдена")
        return self.reviews[submission.review_id]

    def add_review(
        self, submission: Submission, payload: ReviewCreate, kind: ReviewType
    ) -> Review:
        """Сохранить проверку и её связь со сдачей."""
        time = now()
        review = Review(
            id=uuid4(),
            submission_id=submission.id,
            type=kind,
            created_at=time,
            updated_at=time,
            **payload.model_dump(),
        )
        self.reviews[review.id] = review
        self.submissions[submission.id] = submission.model_copy(
            update={"review_id": review.id, "updated_at": time},
        )
        return review
