from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.schemas.availability import (
    AvailabilitySlot,
    DateOverrideResponse,
    TimeWindow,
    WeeklyAvailabilityWindow,
)


def _valid_utc_instants(local_time: datetime, timezone: ZoneInfo) -> list[datetime]:
    instants = []
    for fold in (0, 1):
        candidate = local_time.replace(tzinfo=timezone, fold=fold)
        instant = candidate.astimezone(UTC)
        round_trip = instant.astimezone(timezone).replace(tzinfo=None)
        if round_trip == local_time and instant not in instants:
            instants.append(instant)
    return instants


def generate_candidate_slots(
    *,
    weekly_windows: Sequence[WeeklyAvailabilityWindow],
    date_overrides: Sequence[DateOverrideResponse],
    start_date: date,
    end_date: date,
    duration_minutes: int,
    timezone_name: str,
    now: datetime,
    min_notice_hours: int,
    horizon_days: int,
    slot_step_minutes: int = 30,
    booked_intervals: Sequence[tuple[datetime, datetime]] = (),
    buffer_minutes: int = 0,
    buffer_applies_above_minutes: int = 60,
) -> list[AvailabilitySlot]:
    timezone = ZoneInfo(timezone_name)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")

    weekly_by_day: dict[int, list[TimeWindow]] = {}
    for window in weekly_windows:
        weekly_by_day.setdefault(window.weekday, []).append(window)

    overrides_by_date = {override.local_date: override for override in date_overrides}
    now_utc = now.astimezone(UTC)
    earliest_start = now_utc + timedelta(hours=min_notice_hours)
    latest_start = now_utc + timedelta(days=horizon_days)
    duration = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=slot_step_minutes)
    slots_by_start: dict[datetime, AvailabilitySlot] = {}

    current_date = start_date
    while current_date <= end_date:
        override = overrides_by_date.get(current_date)
        if override is not None:
            windows = [] if override.is_closed else override.windows
        else:
            windows = weekly_by_day.get(current_date.weekday(), [])

        for window in windows:
            local_start = datetime.combine(current_date, window.start_time)
            local_end = datetime.combine(current_date, window.end_time)
            candidate = local_start
            while candidate < local_end:
                for starts_at in _valid_utc_instants(candidate, timezone):
                    ends_at = starts_at + duration
                    local_end_at = ends_at.astimezone(timezone)
                    if (
                        starts_at < earliest_start
                        or starts_at > latest_start
                        or local_end_at.date() != current_date
                        or local_end_at.timetz().replace(tzinfo=None) > window.end_time
                    ):
                        continue
                    candidate_occupied_until = ends_at
                    if duration_minutes > buffer_applies_above_minutes:
                        candidate_occupied_until += timedelta(minutes=buffer_minutes)
                    if any(
                        starts_at < booked_end
                        and booked_start < candidate_occupied_until
                        for booked_start, booked_end in booked_intervals
                    ):
                        continue
                    slots_by_start[starts_at] = AvailabilitySlot(
                        starts_at=starts_at,
                        ends_at=ends_at,
                    )
                candidate += step
        current_date += timedelta(days=1)

    return [slots_by_start[start] for start in sorted(slots_by_start)]


def windows_for_date(
    rows: Sequence[Mapping[str, Any]],
    timezone_name: str,
) -> list[DateOverrideResponse]:
    grouped: dict[date, dict[str, Any]] = {}
    for row in rows:
        local_date = row["local_date"]
        record = grouped.setdefault(
            local_date,
            {
                "local_date": local_date,
                "is_closed": row["is_closed"],
                "windows": [],
                "timezone": timezone_name,
            },
        )
        if not row["is_closed"]:
            record["windows"].append(
                TimeWindow(
                    start_time=row["start_time"],
                    end_time=row["end_time"],
                )
            )

    return [
        DateOverrideResponse(**grouped[local_date]) for local_date in sorted(grouped)
    ]
