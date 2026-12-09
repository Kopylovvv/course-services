"""Подпись уведомлений от сервиса проверки."""

import hmac
import re
from time import time
from typing import Annotated, cast

from fastapi import Header, Request

from src.core.config import Settings
from src.core.errors import ApiError


def sign_webhook(secret: bytes, timestamp: str, body: bytes) -> str:
    """Подписать время отправки и исходные байты тела запроса."""
    message = timestamp.encode("ascii") + b"." + body
    return "sha256=" + hmac.digest(secret, message, "sha256").hex()


async def verify_webhook(
    request: Request,
    timestamps: Annotated[
        list[str] | None,
        Header(alias="X-Timestamp", description="Время Unix в секундах"),
    ] = None,
    signatures: Annotated[
        list[str] | None,
        Header(alias="X-Signature", description="sha256= и HMAC-SHA256 в hex"),
    ] = None,
) -> None:
    """Проверить подпись и срок действия уведомления."""
    settings = cast(Settings, request.app.state.settings).webhook
    secret = settings.secret.get_secret_value().encode()
    if len(secret) < 32:
        raise ApiError(503, "WEBHOOK_NOT_CONFIGURED", "Ключ вебхука не настроен")

    invalid = ApiError(401, "INVALID_SIGNATURE", "Недействительная подпись вебхука")
    if not timestamps or not signatures or len(timestamps) != 1 or len(signatures) != 1:
        raise invalid

    timestamp = timestamps[0]
    if not re.fullmatch(r"[0-9]{1,19}", timestamp):
        raise invalid
    if abs(int(time()) - int(timestamp)) > settings.tolerance:
        raise invalid
    expected = sign_webhook(secret, timestamp, await request.body())
    if not hmac.compare_digest(expected.encode(), signatures[0].encode()):
        raise invalid
