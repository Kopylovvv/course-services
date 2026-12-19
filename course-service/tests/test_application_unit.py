"""правила и преобразования без запуска FastAPI и подключения к базе"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import AnyUrl, BaseModel

from generated.models import Course, CourseStatus, Sort
from src.application.ports import Replay, Repositories
from src.application.queries import PageQuery, patch_fields, sort_by, validate_url
from src.application.rules import course_for, once
from src.core.auth import Principal
from src.core.errors import ApiError

pytestmark = pytest.mark.unit
COURSE = UUID(int=1)
TEACHER = UUID(int=2)
STUDENT = UUID(int=3)
OTHER = UUID(int=4)
NOW = datetime(2026, 1, 15, tzinfo=UTC)


class Patch(BaseModel):
    title: str | None = None
    materials_url: str | None = None


class Answer(BaseModel):
    id: int


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"title": "Новое название"}, {"title": "Новое название"}),
        ({"materials_url": None}, {"materials_url": None}),
        (
            {"materials_url": "https://example.org"},
            {"materials_url": "https://example.org"},
        ),
        (
            {"title": "Название", "materials_url": None},
            {"title": "Название", "materials_url": None},
        ),
    ],
)
def test_patch_preserves_absent_fields(data, expected):
    assert patch_fields(Patch.model_validate(data), "materials_url") == expected


@pytest.mark.parametrize(
    "data", [{}, {"title": None}, {"title": None, "materials_url": None}]
)
def test_patch_rejects_empty_or_forbidden_null(data):
    with pytest.raises(ApiError) as error:
        patch_fields(Patch.model_validate(data), "materials_url")
    assert (error.value.status, error.value.code) == (422, "VALIDATION_ERROR")


@pytest.mark.parametrize("url", [None, "http://example.org", "https://example.org/a"])
def test_validate_accepts_http_address_or_no_url(url):
    validate_url(AnyUrl(url) if url is not None else None)


@pytest.mark.parametrize(
    "url", ["file:///tmp/course", "ftp://example.org", "mailto:user@example.org"]
)
def test_validate_rejects_other_url_schemes(url):
    with pytest.raises(ApiError) as error:
        validate_url(AnyUrl(url))
    assert error.value.code == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    ("offset", "limit", "expected"),
    [(0, 1, [1]), (1, 2, [2, 3]), (2, 3, [3, 4]), (3, 1, [4]), (4, 2, []), (6, 1, [])],
)
def test_pagination_preserves_total_at_end(offset, limit, expected):
    page, info = PageQuery(limit=limit, offset=offset).page([1, 2, 3, 4])
    assert page == expected
    assert (info.total, info.offset, info.limit) == (4, offset, limit)


def course_model(status=CourseStatus.ACTIVE, identifier=COURSE, created=NOW):
    return Course(
        id=identifier,
        teacher_id=TEACHER,
        status=status,
        title="Учебный курс программирования",
        description="Задания для студентов учебного курса программирования.",
        created_at=created,
        updated_at=NOW,
    )


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        (Sort.created_at_asc, [COURSE, TEACHER, OTHER]),
        (Sort.created_at_desc, [OTHER, COURSE, TEACHER]),
    ],
)
def test_sort_uses_id_for_equal_timestamps(order, expected):
    rows = [
        course_model(identifier=TEACHER),
        course_model(identifier=OTHER, created=NOW + timedelta(days=1)),
        course_model(),
    ]
    sort_by(rows, order)
    assert [row.id for row in rows] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "actor_id", "state", "enrolled", "status"),
    [
        ("admin", OTHER, CourseStatus.DRAFT, False, 200),
        ("professor", TEACHER, CourseStatus.ACTIVE, False, 200),
        ("professor", OTHER, CourseStatus.ACTIVE, False, 403),
        ("student", STUDENT, CourseStatus.ACTIVE, True, 200),
        ("student", STUDENT, CourseStatus.ACTIVE, False, 403),
        ("student", STUDENT, CourseStatus.CLOSED, True, 200),
        ("student", STUDENT, CourseStatus.DRAFT, True, 403),
        ("admin", OTHER, None, False, 404),
    ],
)
async def test_course_access_depends_on_role_ownership_and_enrollment(
    role, actor_id, state, enrolled, status
):
    row = course_model(state) if state is not None else None
    lookup = AsyncMock(return_value=enrolled)
    uow = cast(
        Repositories,
        SimpleNamespace(
            courses=SimpleNamespace(get=AsyncMock(return_value=row)),
            enrollments=SimpleNamespace(exists=lookup),
        ),
    )
    actor = Principal(sub=actor_id, role=role)
    if status == 200:
        assert await course_for(uow, COURSE, actor) is row
    else:
        with pytest.raises(ApiError) as error:
            await course_for(uow, COURSE, actor)
        assert error.value.status == status
    if role != "student" or state == CourseStatus.DRAFT:
        lookup.assert_not_awaited()
    else:
        lookup.assert_awaited_once_with(COURSE, actor_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("stored_payload", [None, "body", "different"])
async def test_once_stores_only_the_first_result(monkeypatch, stored_payload):
    monkeypatch.setattr("src.application.rules.now", lambda: NOW)
    scope = (STUDENT, "create_submission", OTHER)
    replay = (
        None
        if stored_payload is None
        else Replay(stored_payload, '{"id":5}', NOW + timedelta(days=1))
    )
    find = AsyncMock(return_value=replay)
    save = AsyncMock()
    uow = cast(
        Repositories, SimpleNamespace(replays=SimpleNamespace(find=find, save=save))
    )
    create = AsyncMock(return_value=Answer(id=8))

    if stored_payload == "different":
        with pytest.raises(ApiError) as error:
            await once(uow, scope, "body", Answer, create)
        assert error.value.code == "IDEMPOTENCY_KEY_CONFLICT"
    else:
        answer, created = await once(uow, scope, "body", Answer, create)
        assert (answer.id, created) == ((8, True) if replay is None else (5, False))

    find.assert_awaited_once_with(scope, NOW)
    if replay is None:
        create.assert_awaited_once()
        save.assert_awaited_once_with(
            scope, Replay("body", '{"id":8}', NOW + timedelta(days=1))
        )
    else:
        create.assert_not_awaited()
        save.assert_not_awaited()
