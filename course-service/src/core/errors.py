"""ошибки API"""


class ApiError(Exception):
    """ошибка с HTTP-статусом и кодом из контракта"""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def forbidden() -> ApiError:
    return ApiError(403, "ACCESS_DENIED", "Недостаточно прав")


def invalid(message: str) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", message)


def conflict(code: str, message: str) -> ApiError:
    return ApiError(409, code, message)
