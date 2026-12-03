from datetime import date, datetime, time
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


class TimeWindow(BaseModel):
    start_time: time
    end_time: time

    @field_validator("start_time", "end_time")
    @classmethod
    def require_local_wall_time(cls, value: time) -> time:
        if value.utcoffset() is not None:
            raise ValueError(
                "Use a local wall-clock time without a timezone, such as 07:00:00"
            )
        return value

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        if self.start_time >= self.end_time:
            raise ValueError("Availability end time must be after start time")
        return self


class WeeklyAvailabilityWindow(TimeWindow):
    weekday: int = Field(ge=0, le=6)


class WeeklyAvailabilityUpdateRequest(BaseModel):
    windows: list[WeeklyAvailabilityWindow] = Field(max_length=56)

    @model_validator(mode="after")
    def reject_overlapping_windows(self) -> Self:
        windows_by_day: dict[int, list[WeeklyAvailabilityWindow]] = {}
        for window in self.windows:
            windows_by_day.setdefault(window.weekday, []).append(window)

        for windows in windows_by_day.values():
            windows.sort(key=lambda item: item.start_time)
            for previous, current in zip(windows, windows[1:]):
                if current.start_time < previous.end_time:
                    raise ValueError("Availability windows must not overlap")
        return self


class WeeklyAvailabilityResponse(BaseModel):
    timezone: str
    windows: list[WeeklyAvailabilityWindow]


class DateOverrideUpdateRequest(BaseModel):
    is_closed: bool
    windows: list[TimeWindow] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_override(self) -> Self:
        if self.is_closed and self.windows:
            raise ValueError("A closed date cannot contain availability windows")
        if not self.is_closed and not self.windows:
            raise ValueError("An open override must contain at least one window")
        ordered = sorted(self.windows, key=lambda item: item.start_time)
        for previous, current in zip(ordered, ordered[1:]):
            if current.start_time < previous.end_time:
                raise ValueError("Availability windows must not overlap")
        return self


class DateOverrideResponse(BaseModel):
    local_date: date
    is_closed: bool
    windows: list[TimeWindow]
    timezone: str


class AvailabilitySlot(BaseModel):
    starts_at: datetime
    ends_at: datetime


class TutorSlotSearchResponse(BaseModel):
    tutor_id: UUID
    timezone: str
    duration_minutes: Literal[30, 60, 90]
    slots: list[AvailabilitySlot]
