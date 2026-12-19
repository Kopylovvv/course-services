"""общие зависимости и ответы API"""

import logging
from contextvars import ContextVar
from datetime import date, datetime
from typing import Annotated, Any, cast
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint

from generated.models import Error, ErrorDetail
from src.application.ports import Post, UnitOfWork
from src.core.auth import Principal, decode_token
from src.core.config import Settings
from src.core.errors import ApiError, invalid
from src.infrastructure.redis_state import RedisState

logger = logging.getLogger(__name__)
request_id = ContextVar[UUID]("request_id")
bearer = HTTPBearer(auto_error=False, scheme_name="bearerAuth", bearerFormat="JWT")
API_ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": Error} for status in (401, 403, 422, 429, 500)
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": Error}}
CONFLICT: dict[int | str, dict[str, Any]] = {409: {"model": Error}}


CREATED: dict[int | str, dict[str, Any]] = {
    201: {"headers": {"Location": {"schema": {"type": "string"}}}}
}
API_ERRORS[401]["headers"] = {"WWW-Authenticate": {"schema": {"type": "string"}}}
API_ERRORS[429]["headers"] = {"Retry-After": {"schema": {"type": "integer"}}}


def created(payload: BaseModel, location: str) -> JSONResponse:
    return JSONResponse(
        payload.model_dump(mode="json"), status_code=201, headers={"Location": location}
    )


def error_response(request: Request, error: ApiError) -> JSONResponse:
    """сформировать тело ошибки по контракту"""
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
        headers["WWW-Authenticate"] = (
            "HMAC" if error.code == "INVALID_SIGNATURE" else "Bearer"
        )
    return JSONResponse(
        payload.model_dump(mode="json"), status_code=error.status, headers=headers
    )


async def correlate(request: Request, call_next: RequestResponseEndpoint) -> Response:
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
    """подключить обработчики ошибок запросов"""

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
        code = {
            404: "ROUTE_NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            429: "RATE_LIMIT_EXCEEDED",
        }.get(exc.status_code, "HTTP_ERROR")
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
    """проверить Bearer-токен"""
    if credentials is None:
        if request.headers.get("Authorization") is None:
            raise ApiError(401, "TOKEN_MISSING", "Токен отсутствует")
        raise ApiError(401, "TOKEN_INVALID", "Токен недействителен")
    settings = cast(Settings, request.app.state.settings)
    actor = decode_token(credentials.credentials, settings.auth)
    cache = await get_redis(request)
    if cache is not None:
        retry_after = await cache.retry_after(actor.sub)
        if retry_after is not None:
            raise HTTPException(
                429,
                "Превышен лимит запросов",
                headers={"Retry-After": str(retry_after)},
            )
    return actor


async def get_redis(request: Request) -> RedisState | None:
    return cast(RedisState | None, request.app.state.redis_state)


async def get_db(request: Request) -> UnitOfWork:
    return cast(UnitOfWork, request.app.state.db)


async def today(request: Request) -> date:
    return datetime.now(request.app.state.settings.timezone).date()


Actor = Annotated[Principal, Depends(authenticate)]
Database = Annotated[UnitOfWork, Depends(get_db)]
RedisResources = Annotated[RedisState | None, Depends(get_redis)]
Today = Annotated[date, Depends(today)]
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


async def post_info(key: IdempotencyKey, day: Today) -> Post:
    return Post(key, day, str(request_id.get()))


PostInfo = Annotated[Post, Depends(post_info)]
