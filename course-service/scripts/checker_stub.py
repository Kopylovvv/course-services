"""Локальный приёмник сдач для ручной проверки вебхука."""

from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, HttpUrl

app = FastAPI(title="Тестовый приёмник сдач")


class Check(BaseModel):
    """Часть запроса, которую использует проверяющий сервис."""

    submission_id: UUID
    repository_url: HttpUrl


@app.post("/checks", status_code=202)
async def accept(
    item: Check,
    idempotency_key: Annotated[UUID, Header()],
    x_request_id: Annotated[UUID, Header()],
) -> dict[str, UUID]:
    """Принять запрос, оставив отправку результата пользователю."""
    if item.submission_id != idempotency_key:
        raise HTTPException(409, "Ключ должен совпадать с UUID сдачи")
    return {"submission_id": item.submission_id, "request_id": x_request_id}
