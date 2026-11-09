"""Ошибки API."""


class ApiError(Exception):
    """Ошибка с HTTP-статусом и кодом из контракта."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def forbidden() -> ApiError:
    """Вернуть ошибку доступа."""
    return ApiError(403, "ACCESS_DENIED", "Недостаточно прав")


def invalid(message: str) -> ApiError:
    """Вернуть ошибку входных данных."""
    return ApiError(422, "VALIDATION_ERROR", message)


def conflict(code: str, message: str) -> ApiError:
    """Вернуть конфликт с текущим состоянием."""
    return ApiError(409, code, message)
