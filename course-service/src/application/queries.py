"""параметры списков и проверка входных данных"""

from operator import attrgetter
from typing import Any
from uuid import UUID

from pydantic import AnyUrl, BaseModel, Field

from generated.models import CourseStatus, Pagination, Sort, Sort4
from src.core.errors import invalid


class PageQuery(BaseModel):
    """общие параметры пагинации"""

    limit: int = Field(default=10, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    def page[T](self, items: list[T]) -> tuple[list[T], Pagination]:
        return (
            items[self.offset : self.offset + self.limit],
            Pagination(limit=self.limit, offset=self.offset, total=len(items)),
        )


class CoursesQuery(PageQuery):
    """фильтры и порядок курсов"""

    status: CourseStatus | None = None
    teacher_id: UUID | None = None
    sort: Sort = Sort.created_at_desc


class AssignmentsQuery(PageQuery):
    """фильтры и порядок заданий"""

    course_id: UUID | None = None
    sort: Sort = Sort.created_at_desc


class StudentsQuery(PageQuery):
    """порядок списка студентов"""

    sort: Sort4 = Sort4.id_asc


def sort_by[T: BaseModel](items: list[T], order: Sort) -> None:
    field, direction = order.value.split(":")
    items.sort(key=attrgetter("id"))
    items.sort(key=attrgetter(field), reverse=direction == "desc")


def patch_fields(payload: BaseModel, *nullable: str) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    if not changes or any(
        value is None and key not in nullable for key, value in changes.items()
    ):
        raise invalid("Передайте хотя бы одно поле. Недопустимое значение null")
    return changes


def validate_url(url: AnyUrl | None) -> None:
    if url is not None and url.scheme not in {"http", "https"}:
        raise invalid("Допустимы ссылки HTTP и HTTPS")
