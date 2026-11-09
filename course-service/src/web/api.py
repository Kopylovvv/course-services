"""Общие зависимости и ответы API."""

import logging
from contextvars import ContextVar
from operator import attrgetter
from typing import Annotated, Any, cast
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AnyUrl, BaseModel, Field
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint

from generated.models import CourseStatus, Error, ErrorDetail, Pagination, Sort, Sort4
from src.core.auth import Principal, decode_token
from src.core.config import Settings
from src.core.errors import ApiError, invalid
from src.core.store import Store

logger = logging.getLogger(__name__)
request_id = ContextVar[UUID]("request_id")
bearer = HTTPBearer(auto_error=False, scheme_name="bearerAuth", bearerFormat="JWT")
API_ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": Error} for status in (401, 403, 422, 500)
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": Error}}
CONFLICT: dict[int | str, dict[str, Any]] = {409: {"model": Error}}


CREATED: dict[int | str, dict[str, Any]] = {
    201: {"headers": {"Location": {"schema": {"type": "string"}}}}
}
API_ERRORS[401]["headers"] = {"WWW-Authenticate": {"schema": {"type": "string"}}}


def created(payload: BaseModel, location: str) -> JSONResponse:
    """Вернуть созданный объект и его адрес."""
    return JSONResponse(
        payload.model_dump(mode="json"), status_code=201, headers={"Location": location}
    )


def error_response(request: Request, error: ApiError) -> JSONResponse:
    """Сформировать тело ошибки по контракту."""
    identifier = cast(UUID, request.state.request_id)
    payload = Error(
        error=ErrorDetail(
            code=error.code,
            message=str(error),
            status=error.status,
            path=request.url.path,
            request_id=identifier,
        )
    )
    headers = {"X-Request-ID": str(identifier)}
    if error.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        payload.model_dump(mode="json"), status_code=error.status, headers=headers
    )


async def correlate(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Передать идентификатор запроса в обработчик и ответ."""
    provided = request.headers.get("X-Request-ID")
    try:
        identifier = UUID(provided) if provided else uuid4()
    except ValueError:
        identifier = uuid4()
    request.state.request_id = identifier
    token = request_id.set(identifier)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = str(identifier)
        return response
    finally:
        request_id.reset(token)


def add_error_handlers(app: FastAPI) -> None:
    """Подключить обработчики ошибок запросов."""

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        return error_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        return error_response(request, invalid("Проверьте параметры запроса"))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if not request.url.path.startswith("/api/v1/"):
            return JSONResponse(
                {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
            )
        code = {404: "ROUTE_NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(
            exc.status_code, "HTTP_ERROR"
        )
        response = error_response(
            request, ApiError(exc.status_code, code, str(exc.detail))
        )
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Request failed: request_id=%s", request.state.request_id, exc_info=exc
        )
        return error_response(
            request, ApiError(500, "INTERNAL_ERROR", "Внутренняя ошибка сервера")
        )


async def authenticate(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
) -> Principal:
    """Проверить Bearer-токен."""
    if credentials is None:
        if request.headers.get("Authorization") is None:
            raise ApiError(401, "TOKEN_MISSING", "Токен отсутствует")
        raise ApiError(401, "TOKEN_INVALID", "Токен недействителен")
    settings = cast(Settings, request.app.state.settings)
    return decode_token(credentials.credentials, settings.auth)


async def get_store(request: Request) -> Store:
    """Получить хранилище приложения."""
    return cast(Store, request.app.state.store)


Actor = Annotated[Principal, Depends(authenticate)]
Database = Annotated[Store, Depends(get_store)]
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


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
    """Отсортировать список; при равенстве оставить UUID по возрастанию."""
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
