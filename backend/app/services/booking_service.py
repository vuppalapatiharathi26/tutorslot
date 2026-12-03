import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from app.schemas.availability import (
    DateOverrideResponse,
    TimeWindow,
    WeeklyAvailabilityWindow,
)
from app.schemas.bookings import BookingHoldRequest


def booking_request_hash(data: BookingHoldRequest) -> str:
    canonical = "|".join(
        (
            str(data.tutor_id),
            data.starts_at.astimezone(UTC).isoformat(),
            str(data.duration_minutes),
        )
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def lesson_price_paise(hourly_rate_paise: int, duration_minutes: int) -> int:
    return int(
        (Decimal(hourly_rate_paise) * duration_minutes / 60).quantize(
            Decimal("1"),
            rounding=ROUND_HALF_UP,
        )
    )


def booking_hold_expiry(now: datetime, hold_minutes: int) -> datetime:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(UTC) + timedelta(minutes=hold_minutes)


def booking_fits_availability(
    *,
    starts_at: datetime,
    ends_at: datetime,
    timezone_name: str,
    weekly_windows: Sequence[WeeklyAvailabilityWindow],
    date_overrides: Sequence[DateOverrideResponse],
) -> bool:
    timezone = ZoneInfo(timezone_name)
    local_start = starts_at.astimezone(timezone)
    local_end = ends_at.astimezone(timezone)
    if local_start.date() != local_end.date():
        return False

    override = next(
        (item for item in date_overrides if item.local_date == local_start.date()),
        None,
    )
    if override is not None:
        windows: Sequence[TimeWindow] = [] if override.is_closed else override.windows
    else:
        windows = [
            item for item in weekly_windows if item.weekday == local_start.weekday()
        ]

    start_time = local_start.timetz().replace(tzinfo=None)
    end_time = local_end.timetz().replace(tzinfo=None)
    return any(
        window.start_time <= start_time and end_time <= window.end_time
        for window in windows
    )
