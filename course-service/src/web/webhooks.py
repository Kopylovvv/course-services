"""Уведомления от внешнего сервиса проверки."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends

from generated.models import Error
from src.application.notifications import Completed, Failed, receive
from src.web.api import Database
from src.web.signature import verify_webhook

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


@router.post(
    "/checker",
    status_code=204,
    dependencies=[Depends(verify_webhook)],
    responses={code: {"model": Error} for code in (401, 404, 409, 422, 500, 503)},
)
async def checker_webhook(
    event: Annotated[Completed | Failed, Body(discriminator="status")],
    db: Database,
) -> None:
    """Принять результат проверки с заголовками X-Timestamp и X-Signature."""
    await receive(event, db)
