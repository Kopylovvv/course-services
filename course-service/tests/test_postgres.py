"""проверить общую базу API и обработчиков на PostgreSQL"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from testcontainers.postgres import PostgresContainer

from generated.models import Enrollment, ReviewCreate, Submission, SubmissionCreate
from src.application.checks import Dispatcher
from src.application.notifications import Completed, receive
from src.application.ports import Post
from src.application.submissions import create_submission
from src.core.config import UserSettings, get_settings
from src.core.errors import ApiError
from src.db.database import SqlDatabase
from tests.test_db import PROF, STUDENT, seed_course

pytestmark = [pytest.mark.integration, pytest.mark.containers]


@pytest.fixture(scope="module")
def postgres_url() -> Iterator[str]:
    with PostgresContainer("postgres:19-alpine", driver="asyncpg") as postgres:
        url = postgres.get_connection_url()
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("DATABASE_URL", url)
            get_settings.cache_clear()
            try:
                config = Config("alembic.ini")
                command.upgrade(config, "head")
                command.check(config)
            finally:
                get_settings.cache_clear()
        yield url


@pytest_asyncio.fixture
async def databases(
    postgres_url: str,
) -> AsyncIterator[tuple[SqlDatabase, SqlDatabase]]:
    first, second = SqlDatabase(postgres_url), SqlDatabase(postgres_url)
    try:
        await first.seed(
            {
                PROF.sub: UserSettings(role="professor", full_name="Преподаватель"),
                STUDENT.sub: UserSettings(role="student", full_name="Студент"),
            }
        )
        yield first, second
    finally:
        await first.close()
        await second.close()


async def enrolled_submission(db: SqlDatabase) -> tuple[SubmissionCreate, Post]:
    course, assignment = await seed_course(db)
    async with db() as uow:
        await uow.enrollments.add(
            Enrollment(
                course_id=course.id,
                student_id=STUDENT.sub,
                created_at=course.created_at,
            )
        )
    payload = SubmissionCreate(
        assignment_id=assignment.id, repository_url="https://example.org/repo"
    )
    return payload, Post(uuid4(), assignment.date_start, str(uuid4()))


@pytest.mark.asyncio
async def test_replay_and_last_attempt_across_pools(
    databases: tuple[SqlDatabase, SqlDatabase],
) -> None:
    first, second = databases
    payload, post = await enrolled_submission(first)
    initial, replay = await asyncio.gather(
        create_submission(payload, post, STUDENT, first),
        create_submission(payload, post, STUDENT, second),
    )
    assert initial[0] == replay[0]
    assert initial[1] != replay[1]

    await create_submission(
        payload, Post(uuid4(), post.today, post.request_id), STUDENT, first
    )
    outcomes = await asyncio.gather(
        create_submission(
            payload, Post(uuid4(), post.today, post.request_id), STUDENT, first
        ),
        create_submission(
            payload, Post(uuid4(), post.today, post.request_id), STUDENT, second
        ),
        return_exceptions=True,
    )
    success = [outcome for outcome in outcomes if isinstance(outcome, tuple)]
    errors = [outcome for outcome in outcomes if isinstance(outcome, ApiError)]
    assert len(success) == len(errors) == 1
    assert success[0][1]
    assert errors[0].code == "ATTEMPTS_LIMIT_EXCEEDED"
    async with second() as uow:
        assert await uow.submissions.attempts(payload.assignment_id, STUDENT.sub) == 3
        assert await uow.outbox.get(success[0][0].id) is not None


@pytest.mark.asyncio
async def test_single_dispatch_and_duplicate_callback_across_pools(
    databases: tuple[SqlDatabase, SqlDatabase],
) -> None:
    first, second = databases
    payload, post = await enrolled_submission(first)
    submission, _ = await create_submission(payload, post, STUDENT, first)
    calls: list[tuple[UUID, str]] = []

    class Checker:
        async def check(self, submission: Submission, request_id: str) -> None:
            calls.append((submission.id, request_id))

    await asyncio.gather(
        Dispatcher(first, Checker(), lease=60).process(submission.id),
        Dispatcher(second, Checker(), lease=60).process(submission.id),
    )
    assert calls == [(submission.id, post.request_id)]

    notification = Completed(
        event_id=uuid4(),
        submission_id=submission.id,
        status="COMPLETED",
        review=ReviewCreate(feedback="Проверка пройдена", status="PASSED", mark=9.5),
    )
    await asyncio.gather(receive(notification, first), receive(notification, second))
    async with second() as uow:
        result = await uow.submissions.get(submission.id)
        assert result is not None and result.status == "COMPLETED"
        review = await uow.reviews.get(submission.id)
        assert review is not None and review.id == result.review_id
        assert review.mark == 9.5
        assert await uow.outbox.get(submission.id) is None
        receipt = await uow.inbox.get(notification.event_id)
        assert receipt is not None and receipt.submission_id == submission.id
