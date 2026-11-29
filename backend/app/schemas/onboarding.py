from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class TutorRegistrationRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    timezone: str = "Asia/Kolkata"
    headline: str = Field(min_length=5, max_length=160)
    bio: str = Field(min_length=20, max_length=3000)
    hourly_rate_paise: int = Field(gt=0, le=10_000_000)
    languages: list[str] = Field(default_factory=list, max_length=10)
    qualifications: str | None = Field(default=None, max_length=2000)
    experience_years: int | None = Field(default=None, ge=0, le=80)
    work_history: list[dict[str, str]] = Field(default_factory=list, max_length=20)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if "@" not in value or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("Enter a valid email address")
        return value

    @field_validator("full_name", "headline", "bio")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("languages")
    @classmethod
    def normalize_languages(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values if value.strip()]
        if len(normalized) != len(set(value.casefold() for value in normalized)):
            raise ValueError("Languages must not contain duplicates")
        return normalized


class TutorRegistrationResponse(BaseModel):
    user_id: UUID
    tutor_id: UUID
    application_id: UUID
    email: str
    role: Literal["tutor"] = "tutor"
    application_status: Literal["pending"] = "pending"
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class TutorApplicationListItem(BaseModel):
    application_id: UUID
    tutor_id: UUID
    full_name: str
    email: str
    submitted_at: datetime
    details: dict


class ApplicationDecisionRequest(BaseModel):
    status: Literal["approved", "rejected"]
    decision_note: str | None = Field(default=None, max_length=1000)

    @field_validator("decision_note")
    @classmethod
    def validate_decision_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Decision note must contain at least 10 characters")
        return value


class ApplicationDecisionResponse(BaseModel):
    application_id: UUID
    application_status: Literal["approved", "rejected"]
    tutor_status: Literal["active", "rejected"]
