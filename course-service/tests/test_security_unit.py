"""изолированные проверки токенов, ролей и подписей уведомлений"""

import hmac
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID

import jwt
import pytest
from fastapi import Request
from pydantic import SecretStr

from src.core.auth import Principal, decode_token
from src.core.config import AuthSettings, WebhookSettings
from src.core.errors import ApiError
from src.web.signature import sign_webhook, verify_webhook

pytestmark = pytest.mark.unit
USER = UUID("3b5576da-33b6-484b-83b9-6785c46ca5a8")
KEY = "jwt-unit-signature-test-secret-value-64-bytes-" * 2
WEBHOOK_KEY = b"webhook-unit-test-secret-at-least-32-bytes"
STAMP = "1800000000"
BODY = b'{"status":"COMPLETED"}'


@pytest.fixture
def claims() -> dict[str, object]:
    return {
        "sub": str(USER),
        "role": "student",
        "iss": "course-service",
        "aud": "course-service",
        "exp": 4102444800,
    }


@pytest.fixture
def settings() -> AuthSettings:
    return AuthSettings(secret=SecretStr(KEY))


def test_decode_valid_token(claims, settings):
    assert decode_token(
        jwt.encode(claims, KEY, algorithm="HS256"), settings
    ) == Principal(sub=USER, role="student")


@pytest.mark.parametrize("claim", ["sub", "role", "iss", "aud", "exp"])
def test_decode_requires_claim(claim, claims, settings):
    del claims[claim]
    with pytest.raises(ApiError) as error:
        decode_token(jwt.encode(claims, KEY, algorithm="HS256"), settings)
    assert (error.value.status, error.value.code) == (401, "TOKEN_INVALID")


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"sub": "no-uuid"}, "TOKEN_INVALID"),
        ({"role": "owner"}, "TOKEN_INVALID"),
        ({"iss": "another-service"}, "TOKEN_INVALID"),
        ({"aud": "another-client"}, "TOKEN_INVALID"),
        ({"exp": 1}, "TOKEN_EXPIRED"),
        ({"exp": "soon"}, "TOKEN_INVALID"),
    ],
)
def test_decode_validates_claim_value(changes, code, claims, settings):
    with pytest.raises(ApiError) as error:
        decode_token(jwt.encode(claims | changes, KEY, algorithm="HS256"), settings)
    assert (error.value.status, error.value.code) == (401, code)


@pytest.mark.parametrize(
    ("key", "algorithm"),
    [("a-different-test-key-longer-than-32-bytes", "HS256"), (KEY, "HS512")],
)
def test_decode_requires_expected_signature(claims, settings, key, algorithm):
    encoded = jwt.encode(claims, key, algorithm=algorithm)
    with pytest.raises(ApiError, match="Токен недействителен"):
        decode_token(encoded, settings)


@pytest.mark.parametrize("token", ["", "bad-token"])
def test_decode_rejects_malformed_token(token, settings):
    with pytest.raises(ApiError) as error:
        decode_token(token, settings)
    assert error.value.code == "TOKEN_INVALID"


def test_decode_requires_configured_secret(claims):
    with pytest.raises(ApiError, match="не настроена"):
        decode_token(jwt.encode(claims, KEY, algorithm="HS256"), AuthSettings())


@pytest.mark.parametrize(
    ("role", "allowed", "granted"),
    [
        ("admin", ("admin",), True),
        ("admin", ("professor",), False),
        ("professor", ("admin", "professor"), True),
        ("professor", ("student",), False),
        ("student", ("student",), True),
        ("student", ("admin", "professor"), False),
    ],
)
def test_role_requirement(role, allowed, granted):
    actor = Principal(sub=USER, role=role)
    if granted:
        actor.require(*allowed)
    else:
        with pytest.raises(ApiError) as error:
            actor.require(*allowed)
        assert (error.value.status, error.value.code) == (403, "ACCESS_DENIED")


def signed(stamp: str = STAMP, body: bytes = BODY) -> str:
    message = stamp.encode() + b"." + body
    return "sha256=" + hmac.new(WEBHOOK_KEY, message, "sha256").hexdigest()


def webhook_request(body: bytes = BODY, key: bytes = WEBHOOK_KEY) -> Request:
    settings = WebhookSettings(secret=SecretStr(key.decode()), tolerance=300)
    return cast(
        Request,
        SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(settings=SimpleNamespace(webhook=settings))
            ),
            body=AsyncMock(return_value=body),
        ),
    )


def test_webhook_signs_the_timestamp_and_exact_body():
    assert sign_webhook(WEBHOOK_KEY, STAMP, BODY) == signed()
    assert sign_webhook(WEBHOOK_KEY, STAMP, BODY + b" ") != signed()


@pytest.mark.asyncio
@pytest.mark.parametrize("delta", [-300, 0, 300])
async def test_webhook_accepts_signed_body_at_time_boundary(monkeypatch, delta):
    monkeypatch.setattr("src.web.signature.time", lambda: int(STAMP) + delta)
    await verify_webhook(webhook_request(), [STAMP], [signed()])


@pytest.mark.asyncio
@pytest.mark.parametrize("delta", [-301, 301])
async def test_webhook_rejects_timestamp_outside_window(monkeypatch, delta):
    monkeypatch.setattr("src.web.signature.time", lambda: int(STAMP) + delta)
    with pytest.raises(ApiError) as error:
        await verify_webhook(webhook_request(), [STAMP], [signed()])
    assert error.value.code == "INVALID_SIGNATURE"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("times", "signatures"),
    [
        ([], [signed()]),
        ([STAMP], []),
        ([STAMP, STAMP], [signed()]),
        ([STAMP], [signed(), signed()]),
        (["not-a-time"], [signed()]),
        (["18000000000000000000"], [signed()]),
        ([STAMP], ["sha256=00"]),
    ],
)
async def test_webhook_rejects_invalid_headers(monkeypatch, times, signatures):
    monkeypatch.setattr("src.web.signature.time", lambda: int(STAMP))
    with pytest.raises(ApiError) as error:
        await verify_webhook(webhook_request(), times, signatures)
    assert (error.value.status, error.value.code) == (401, "INVALID_SIGNATURE")


@pytest.mark.asyncio
async def test_webhook_rejects_changed_body(monkeypatch):
    monkeypatch.setattr("src.web.signature.time", lambda: int(STAMP))
    with pytest.raises(ApiError) as error:
        await verify_webhook(webhook_request(BODY + b" "), [STAMP], [signed()])
    assert error.value.code == "INVALID_SIGNATURE"


@pytest.mark.asyncio
async def test_webhook_requires_configured_secret():
    with pytest.raises(ApiError) as error:
        await verify_webhook(webhook_request(key=b""), [STAMP], [signed()])
    assert (error.value.status, error.value.code) == (503, "WEBHOOK_NOT_CONFIGURED")
