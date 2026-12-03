from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


class SubjectResponse(BaseModel):
    id: int
    name: str


class SubjectCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Subject name must contain at least 2 characters")
        return value


class TutorProfileResponse(BaseModel):
    tutor_id: UUID
    full_name: str
    headline: str | None
    bio: str | None
    hourly_rate_paise: int
    languages: list[str]
    qualifications: str | None
    experience_years: int | None
    subjects: list[str]
    rating_avg: float | None
    rating_count: int


class MyTutorProfileResponse(TutorProfileResponse):
    tutor_status: str
    is_published: bool


class TutorProfileUpdateRequest(BaseModel):
    headline: str | None = Field(default=None, min_length=5, max_length=160)
    bio: str | None = Field(default=None, min_length=20, max_length=3000)
    hourly_rate_paise: int | None = Field(default=None, gt=0, le=10_000_000)
    languages: list[str] | None = Field(default=None, max_length=10)
    qualifications: str | None = Field(default=None, max_length=2000)
    experience_years: int | None = Field(default=None, ge=0, le=80)
    is_published: bool | None = None

    @field_validator("headline", "bio", "qualifications")
    @classmethod
    def normalize_text(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @field_validator("languages")
    @classmethod
    def normalize_languages(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        normalized = [value.strip() for value in values if value.strip()]
        if len(normalized) != len(set(value.casefold() for value in normalized)):
            raise ValueError("Languages must not contain duplicates")
        return normalized

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set:
            raise ValueError("At least one profile field must be provided")
        for field in (
            "headline",
            "bio",
            "hourly_rate_paise",
            "languages",
            "is_published",
        ):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        if "headline" in self.model_fields_set and len(self.headline) < 5:
            raise ValueError("Headline must contain at least 5 characters")
        if "bio" in self.model_fields_set and len(self.bio) < 20:
            raise ValueError("Bio must contain at least 20 characters")
        return self


class TutorSubjectsUpdateRequest(BaseModel):
    subject_ids: list[int] = Field(max_length=20)

    @field_validator("subject_ids")
    @classmethod
    def validate_subject_ids(cls, values: list[int]) -> list[int]:
        if len(values) != len(set(values)):
            raise ValueError("Subject IDs must not contain duplicates")
        return values
