from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class BookingHoldRequest(BaseModel):
    tutor_id: UUID
    starts_at: datetime
    duration_minutes: Literal[30, 60, 90]

    @field_validator("starts_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("starts_at must include a UTC offset or Z")
        return value


class BookingResponse(BaseModel):
    id: UUID
    tutor_id: UUID
    student_id: UUID
    starts_at: datetime
    ends_at: datetime
    duration_minutes: Literal[30, 60, 90]
    hourly_rate_paise: int
    amount_due_paise: int
    status: Literal["pending_payment", "confirmed", "expired", "cancelled"]
    attendance_status: Literal["not_recorded", "student_missed"] = "not_recorded"
    payment_status: Literal[
        "unpaid",
        "order_created",
        "paid",
        "refund_required",
        "refund_pending",
        "refunded",
    ] = "unpaid"
    cancellation_reason: str | None = None
    hold_expires_at: datetime | None
    created_at: datetime


class BookingListResponse(BaseModel):
    bookings: list[BookingResponse]
    total: int


class BookingAttendanceResponse(BaseModel):
    booking_id: UUID
    attendance_status: Literal["student_missed"]
    emails_sent: int
    emails_failed: int


class BookingCancellationResponse(BaseModel):
    booking_id: UUID
    booking_status: Literal["cancelled"]
    payment_status: Literal[
        "unpaid",
        "order_created",
        "paid",
        "refund_required",
        "refund_pending",
        "refunded",
    ]
    emails_sent: int
    emails_failed: int


class BookingConflictResponse(BaseModel):
    detail: str = Field(
        description="The requested time is unavailable or conflicts with another booking."
    )
