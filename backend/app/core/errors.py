from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int,
        details: dict | None = None,
    ):
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        super().__init__(message)


class SlotTakenError(AppError):
    def __init__(self):
        super().__init__(
            "SLOT_TAKEN",
            "This slot was just booked.",
            409,
        )


class StudentBusyError(AppError):
    def __init__(self):
        super().__init__(
            "STUDENT_BUSY",
            "The student already has a class at that time.",
            409,
        )


class OutsideAvailabilityError(AppError):
    def __init__(self):
        super().__init__(
            "OUTSIDE_AVAILABILITY",
            "Slot is not inside the tutor's availability.",
            400,
        )


class TooSoonError(AppError):
    def __init__(self):
        super().__init__(
            "TOO_SOON",
            "Booking must start at least 2 hours from now.",
            400,
        )


class TooFarError(AppError):
    def __init__(self):
        super().__init__(
            "TOO_FAR",
            "Booking cannot be more than 30 days ahead.",
            400,
        )


class TutorNotActiveError(AppError):
    def __init__(self):
        super().__init__(
            "TUTOR_NOT_ACTIVE",
            "Tutor is not approved, published, or is suspended.",
            409,
        )


class HoldExpiredError(AppError):
    def __init__(self):
        super().__init__(
            "HOLD_EXPIRED",
            "The payment hold has expired.",
            409,
        )


class TimeOffConflictError(AppError):
    def __init__(self, details=None):
        super().__init__(
            "TIME_OFF_CONFLICT",
            "Time off overlaps confirmed bookings.",
            409,
            details,
        )


class ReapplyLockedError(AppError):
    def __init__(self, details=None):
        super().__init__(
            "REAPPLY_LOCKED",
            "Tutor reapplication is temporarily locked.",
            403,
            details,
        )


class ApplicationNotPendingError(AppError):
    def __init__(self):
        super().__init__(
            "APPLICATION_NOT_PENDING",
            "The application has already been decided.",
            409,
        )


class NoteRequiredError(AppError):
    def __init__(self):
        super().__init__(
            "NOTE_REQUIRED",
            "A reason of at least 10 characters is required.",
            422,
        )


class ChoiceClosedError(AppError):
    def __init__(self):
        super().__init__(
            "CHOICE_CLOSED",
            "The 7-day refund or credit choice window has passed.",
            409,
        )


class CreditExpiredError(AppError):
    def __init__(self):
        super().__init__(
            "CREDIT_EXPIRED",
            "This credit has expired.",
            409,
        )


class InvalidFileError(AppError):
    def __init__(self):
        super().__init__(
            "INVALID_FILE",
            "File must be a valid JPEG or PNG no larger than 5 MB.",
            400,
        )


class RateLimitedError(AppError):
    def __init__(self):
        super().__init__(
            "RATE_LIMITED",
            "Too many requests. Please try again later.",
            429,
        )


def register_error_handlers(app: FastAPI):

    @app.exception_handler(AppError)
    async def app_error_handler(
        request: Request,
        exc: AppError,
    ):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request,
        exc: RequestValidationError,
    ):
        errors = [
            {key: value for key, value in error.items() if key != "ctx"}
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "details": {
                        "errors": jsonable_encoder(errors),
                    },
                }
            },
        )
