"""Проверки на временных файлах SQLite."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.orm import selectinload

from generated.models import (
    Assignment,
    Course,
    CourseStatus,
    Enrollment,
    Review,
    Submission,
)
from src.application.ports import Event, Replay
from src.core.auth import Principal
from src.core.config import UserSettings, get_settings
from src.core.errors import ApiError
from src.db.database import SqlDatabase
from src.db.models import Base
from src.db.models import Course as CourseRow

PROF = Principal(sub=uuid4(), role="professor")
STUDENT = Principal(sub=uuid4(), role="student")
ADMIN = Principal(sub=uuid4(), role="admin")


def test_migrations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Вернуться к пустой базе и восстановить схему только из миграций."""
    file = tmp_path / "alembic.db"
    url = f"sqlite+aiosqlite:///{file}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config("alembic.ini")
    engine = create_engine(f"sqlite:///{file}")
    try:
        assert get_settings().database_url == url
        command.upgrade(config, "head")
        tables = set(Base.metadata.tables) | {"alembic_version"}
        assert set(inspect(engine).get_table_names()) == tables
        command.downgrade(config, "base")
        assert inspect(engine).get_table_names() == ["alembic_version"]
        command.upgrade(config, "head")
        command.check(config)
    finally:
        engine.dispose()
        get_settings.cache_clear()


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[SqlDatabase]:
    db = SqlDatabase(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    try:
        async with db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await db.seed(
            {
                PROF.sub: UserSettings(role=PROF.role, full_name="Михаил"),
                STUDENT.sub: UserSettings(role=STUDENT.role, full_name="Александр"),
            }
        )
        yield db
    finally:
        await db.close()


async def seed_course(db: SqlDatabase) -> tuple[Course, Assignment]:
    now = datetime.now(UTC)
    course = Course(
        id=uuid4(),
        title="Серверное программирование",
        teacher_id=PROF.sub,
        description="Разработка приложения на Python и FastAPI",
        status="ACTIVE",
        created_at=now,
        updated_at=now,
    )
    assignment = Assignment(
        id=uuid4(),
        course_id=course.id,
        title="ORM",
        description="Создать модели",
        attempts_limit=3,
        date_start=now.date(),
        date_end=now.date(),
        materials_url="https://example.org/labs/5",
        created_at=now,
        updated_at=now,
    )
    async with db() as uow:
        await uow.courses.save(course)
        await uow.assignments.save(assignment)
    return course, assignment


@pytest.mark.asyncio
async def test_visibility_and_constraints(database: SqlDatabase) -> None:
    course, task = await seed_course(database)
    enrollment = Enrollment(
        course_id=course.id, student_id=STUDENT.sub, created_at=course.created_at
    )
    async with database() as uow:
        assert await uow.users.get(uuid4()) is None
        assert (await uow.users.get(PROF.sub)).role == "professor"
        assert await uow.courses.visible(ADMIN) == [course]
        assert await uow.courses.visible(PROF) == [course]
        assert await uow.courses.visible(STUDENT) == []
        assert await uow.assignments.visible(STUDENT) == []
        assert await uow.courses.has_dependents(course.id)
        await uow.enrollments.add(enrollment)
        assert await uow.enrollments.exists(course.id, STUDENT.sub)
        assert (await uow.enrollments.students(course.id))[0].full_name == "Александр"
        assert await uow.assignments.visible(STUDENT) == [task]
        assert await uow.courses.visible(STUDENT) == [course]
        await uow.courses.save(course.model_copy(update={"status": CourseStatus.DRAFT}))
        assert await uow.courses.visible(STUDENT) == []
    with pytest.raises(ApiError) as duplicate:
        async with database() as uow:
            await uow.assignments.delete(task.id)
            await uow.enrollments.add(enrollment)
    assert duplicate.value.status == 409
    async with database() as uow:
        assert await uow.assignments.get(task.id) == task
        await uow.assignments.delete(task.id)
        assert await uow.enrollments.remove(course.id, STUDENT.sub)
        assert not await uow.courses.has_dependents(course.id)
        await uow.courses.delete(course.id)
        assert await uow.courses.get(course.id) is None


@pytest.mark.asyncio
async def test_outbox_and_review(database: SqlDatabase) -> None:
    _, task = await seed_course(database)
    now = task.created_at
    sub = Submission(
        id=uuid4(),
        assignment_id=task.id,
        student_id=STUDENT.sub,
        repository_url="https://example.org/repo",
        artifacts_url=None,
        status="SUBMITTED",
        review_id=None,
        submitted_at=now,
        created_at=now,
        updated_at=now,
    )
    message = Event(sub.id, str(uuid4()))
    with pytest.raises(RuntimeError):
        async with database() as uow:
            await uow.submissions.save(sub)
            await uow.outbox.save(message)
            raise RuntimeError("Прервать транзакцию")
    async with database() as uow:
        assert await uow.submissions.get(sub.id) is None
        assert await uow.outbox.get(sub.id) is None
        await uow.submissions.save(sub)
        await uow.outbox.save(message)
    await database.close()
    async with database() as uow:
        assert await uow.outbox.get(sub.id) == message
        assert await uow.outbox.pending(now) == [sub.id]
        assert await uow.submissions.get(sub.id) == sub
        assert await uow.submissions.attempts(task.id, STUDENT.sub) == 1
        assert await uow.submissions.max_attempts(task.id) == 1
        await uow.outbox.save(replace(message, claimed_at=now))
        assert await uow.outbox.pending(now) == []
        assert await uow.outbox.pending(now + timedelta(minutes=1)) == [sub.id]
    review = Review(
        id=uuid4(),
        submission_id=sub.id,
        type="auto",
        feedback="Готово",
        status="PASSED",
        mark=9.5,
        created_at=now,
        updated_at=now,
    )
    async with database() as uow:
        await uow.reviews.save(review)
        await uow.outbox.remove(sub.id)
    async with database() as uow:
        assert (await uow.submissions.get(sub.id)).review_id == review.id
        assert await uow.reviews.get(sub.id) == review
        assert not await uow.outbox.pending(now)


@pytest.mark.asyncio
async def test_concurrent_replays(database: SqlDatabase) -> None:
    now = datetime.now(UTC)
    scope = (ADMIN.sub, "create_course", uuid4())

    async def post() -> Replay:
        async with database() as uow:
            found = await uow.replays.find(scope, now)
            if found is not None:
                return found
            value = Replay("{}", str(uuid4()), now + timedelta(days=1))
            await uow.replays.save(scope, value)
            return value

    first, second = await asyncio.gather(post(), post())
    assert first == second
    async with database() as uow:
        assert await uow.replays.find(scope, first.expires) is None


@pytest.mark.asyncio
async def test_n_plus_one(database: SqlDatabase) -> None:
    """Сравнить число запросов для одних и тех же четырёх курсов."""
    for _ in range(4):
        await seed_course(database)
    statements = []

    @event.listens_for(database.engine.sync_engine, "before_cursor_execute")
    def count_select(_conn, _cursor, statement, *_args):
        if statement.startswith("SELECT"):
            statements.append(statement)

    async def load(eager: bool) -> set:
        query = select(CourseRow)
        if eager:
            query = query.options(selectinload(CourseRow.assignments))
        async with database.sessions() as session:
            courses = await session.scalars(query)
            return {
                task.id
                for course in courses
                for task in await course.awaitable_attrs.assignments
            }

    lazy_ids = await load(False)
    lazy_count = len(statements)
    statements.clear()
    eager_ids = await load(True)
    print(f"4 курса, SELECT с lazy={lazy_count}, с selectinload={len(statements)}")
    assert eager_ids == lazy_ids and len(eager_ids) == 4
    assert lazy_count == 5 and len(statements) == 2
