class AppError(Exception):
    """A safe error message intended for the API client."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def bad_request(message):
    return AppError(400, "invalid_request", message)


def not_found(message="Запись не найдена."):
    return AppError(404, "not_found", message)


def conflict(message):
    return AppError(409, "conflict", message)
