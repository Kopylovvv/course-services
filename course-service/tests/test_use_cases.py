"""сценарии без FastAPI, сетевых запросов и базы данных"""

import asyncio
from datetime import date, timedelta
from uuid import uuid4

import pytest

from generated.models import AssignmentCreate, CourseCreate, SubmissionCreate
from src.application.assignments import create_assignment
from src.application.checks import CheckFailed, CheckResult, Dispatcher
from src.application.courses import create_course, enroll_student
from src.application.ports import Post
from src.application.submissions import create_submission, get_submission
from src.core.auth import Principal
from src.core.config import UserSettings
from src.infrastructure.memory import MemoryDatabase, Outbox

pytestmark = pytest.mark.integration


async def prepare():
    admin = Principal(sub=uuid4(), role="admin")
    teacher = Principal(sub=uuid4(), role="professor")
    student = Principal(sub=uuid4(), role="student")
    db = MemoryDatabase(
        {
            teacher.sub: UserSettings(role=teacher.role, full_name="Преподаватель"),
            student.sub: UserSettings(role=student.role, full_name="Студент"),
        }
    )
    course = await create_course(
        CourseCreate(
            title="Разработка на Python",
            description="Асинхронные приложения и базы данных",
            teacher_id=teacher.sub,
            status="ACTIVE",
        ),
        uuid4(),
        admin,
        db,
    )
    await enroll_student(course.id, student.sub, uuid4(), admin, db)
    post = Post(uuid4(), date.today(), str(uuid4()))
    task = await create_assignment(
        AssignmentCreate(
            course_id=course.id,
            title="Очередь",
            description="Записать событие",
            date_start=post.today,
            date_end=post.today,
        ),
        uuid4(),
        teacher,
        db,
    )
    payload = SubmissionCreate(
        assignment_id=task.id, repository_url="https://example.org/code"
    )
    return db, student, post, payload


@pytest.mark.asyncio
async def test_failed_outbox_write_rolls_back_submission(monkeypatch):
    db, student, post, payload = await prepare()

    async def fail(_repo, _event):
        raise RuntimeError("Очередь недоступна")

    with monkeypatch.context() as patch:
        patch.setattr(Outbox, "save", fail)
        with pytest.raises(RuntimeError, match="Очередь"):
            await create_submission(payload, post, student, db)
    assert not db.tables.submissions and not db.tables.outbox
    _, is_new = await create_submission(payload, post, student, db)
    assert is_new and len(db.tables.submissions) == 1


@pytest.mark.asyncio
async def test_worker_recovers_after_interruption(monkeypatch):
    db, student, post, payload = await prepare()
    submission, _ = await create_submission(payload, post, student, db)
    calls = []

    class Checker:
        async def check(self, item, request_id):
            calls.append((item.id, request_id))
            assert not db.lock.locked()
            return CheckResult()

    dispatcher = Dispatcher(db, Checker(), lease=30)
    event, _ = await dispatcher.claim(submission.id)
    await dispatcher.recover()
    assert not calls
    later = event.claimed_at + timedelta(seconds=31)
    monkeypatch.setattr("src.application.checks.now", lambda: later)
    await asyncio.gather(dispatcher.recover(), dispatcher.process(submission.id))
    assert calls == [(submission.id, post.request_id)]
    assert not db.tables.outbox
    assert (await get_submission(submission.id, student, db)).status == "COMPLETED"
    replay, is_new = await create_submission(payload, post, student, db)
    assert not is_new and replay == submission and not db.tables.outbox


@pytest.mark.asyncio
async def test_lost_callback_is_requested_again(monkeypatch):
    db, student, post, payload = await prepare()
    submission, _ = await create_submission(payload, post, student, db)
    calls = []

    class Checker:
        async def check(self, item, request_id):
            calls.append((item.id, request_id))
            if len(calls) == 1:
                return None
            if len(calls) == 2:
                raise CheckFailed("Повторный запрос не дошёл")
            return CheckResult()

    dispatcher = Dispatcher(db, Checker(), lease=10)
    clock = submission.created_at
    monkeypatch.setattr("src.application.checks.now", lambda: clock)
    for expected in ("PROCESSING", "PROCESSING", "COMPLETED"):
        await dispatcher.recover()
        assert (await get_submission(submission.id, student, db)).status == expected
        clock += timedelta(seconds=11)
    assert calls == [(submission.id, post.request_id)] * 3
    assert not db.tables.outbox
