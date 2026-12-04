from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class OwnerTutorListItem(BaseModel):
    tutor_id: UUID
    full_name: str
    email: str
    tutor_status: Literal["pending", "active", "rejected", "suspended"]
    is_published: bool
    pending_refunds: int
    pending_emails: int


class TutorSuspensionRequest(BaseModel):
    reason: str = Field(min_length=10, max_length=1000)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Reason must contain at least 10 characters")
        return value


class TutorStatusChangeResponse(BaseModel):
    tutor_id: UUID
    tutor_status: Literal["active", "suspended"]
    is_published: bool
    cancelled_lessons: int = 0
    released_holds: int = 0
    refunds_requested: int = 0
    refunds_failed: int = 0
    emails_sent: int = 0
    emails_failed: int = 0


class OwnerTutorEmailRetryResponse(BaseModel):
    attempted: int
    sent: int
    failed: int
