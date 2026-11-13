"""Параметры списков и проверка входных данных."""

from operator import attrgetter
from typing import Any
from uuid import UUID

from pydantic import AnyUrl, BaseModel, Field

from generated.models import CourseStatus, Pagination, Sort, Sort4
from src.core.errors import invalid


class PageQuery(BaseModel):
    """Общие параметры пагинации."""

    limit: int = Field(default=10, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    def page[T](self, items: list[T]) -> tuple[list[T], Pagination]:
        """Вернуть запрошенную часть отсортированного списка."""
        return (
            items[self.offset : self.offset + self.limit],
            Pagination(limit=self.limit, offset=self.offset, total=len(items)),
        )


class CoursesQuery(PageQuery):
    """Фильтры и порядок курсов."""

    status: CourseStatus | None = None
    teacher_id: UUID | None = None
    sort: Sort = Sort.created_at_desc


class AssignmentsQuery(PageQuery):
    """Фильтры и порядок заданий."""

    course_id: UUID | None = None
    sort: Sort = Sort.created_at_desc


class StudentsQuery(PageQuery):
    """Порядок списка студентов."""

    sort: Sort4 = Sort4.id_asc


def sort_by[T: BaseModel](items: list[T], order: Sort) -> None:
    """При равенстве значений упорядочить записи по возрастанию UUID."""
    field, direction = order.value.split(":")
    items.sort(key=attrgetter("id"))
    items.sort(key=attrgetter(field), reverse=direction == "desc")


def patch_fields(payload: BaseModel, *nullable: str) -> dict[str, Any]:
    """Получить только переданные поля и проверить null."""
    changes = payload.model_dump(exclude_unset=True)
    if not changes or any(
        value is None and key not in nullable for key, value in changes.items()
    ):
        raise invalid("Передайте хотя бы одно поле. Недопустимое значение null")
    return changes


def validate_url(url: AnyUrl | None) -> None:
    """Разрешить только HTTP и HTTPS."""
    if url is not None and url.scheme not in {"http", "https"}:
        raise invalid("Допустимы ссылки HTTP и HTTPS")
