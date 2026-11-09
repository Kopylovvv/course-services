"""Проверка JWT и роли."""

from uuid import UUID

import jwt
from pydantic import BaseModel

from src.core.config import AuthSettings, Role
from src.core.errors import ApiError, forbidden


class Principal(BaseModel):
    """Идентификатор и роль из проверенного токена."""

    sub: UUID
    role: Role

    def require(self, *roles: Role) -> None:
        """Проверить роль для операции."""
        if self.role not in roles:
            raise forbidden()


def decode_token(token: str, settings: AuthSettings) -> Principal:
    """Проверить подпись и обязательные поля токена."""
    secret = settings.secret.get_secret_value()
    if len(secret.encode()) < 32:
        raise ApiError(401, "TOKEN_INVALID", "Проверка токена не настроена")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer=settings.issuer,
            audience=settings.audience,
            options={"require": ["sub", "role", "exp", "iss", "aud"]},
        )
        return Principal.model_validate(claims)
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(401, "TOKEN_EXPIRED", "Срок действия токена истёк") from exc
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError) as exc:
        raise ApiError(401, "TOKEN_INVALID", "Токен недействителен") from exc
