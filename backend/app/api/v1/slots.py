from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import CurrentUser, get_db, require_role
from app.schemas.availability import (
    DateOverrideResponse,
    DateOverrideUpdateRequest,
    TutorSlotSearchResponse,
    WeeklyAvailabilityResponse,
    WeeklyAvailabilityUpdateRequest,
    WeeklyAvailabilityWindow,
)
from app.services.booking_service import booking_fits_availability
from app.services.slots import generate_candidate_slots, windows_for_date

router = APIRouter(tags=["Tutor availability and slots"])


async def _get_tutor_id(
    session: AsyncSession,
    user_id: UUID,
    *,
    lock: bool = False,
    reject_suspended: bool = False,
) -> UUID:
    lock_clause = "FOR UPDATE" if lock else ""
    tutor = (
        (
            await session.execute(
                text(
                    f"""
                SELECT id, status
                FROM tutors
                WHERE user_id = :user_id
                {lock_clause}
            """
                ),
                {"user_id": user_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if tutor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tutor profile not found",
        )
    if reject_suspended and tutor["status"] == "suspended":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Suspended tutors cannot change availability",
        )
    return tutor["id"]


def _get_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tutor account has an invalid timezone",
        )


def _check_date_range(start_date: date, end_date: date) -> None:
    if end_date < start_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be on or after start_date",
        )
    if (end_date - start_date).days > settings.BOOKING_HORIZON_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Date range cannot exceed {settings.BOOKING_HORIZON_DAYS} days",
        )


async def _find_schedule_conflicts(
    *,
    session: AsyncSession,
    tutor_id: UUID,
    timezone_name: str,
    local_date: date | None = None,
) -> list[UUID]:
    timezone = _get_timezone(timezone_name)
    if local_date is None:
        date_filter = "AND starts_at > now()"
        date_params = {}
        override_filter = "AND local_date >= :today"
        today = datetime.now(UTC).astimezone(timezone).date()
        override_params = {"today": today}
    else:
        range_start = datetime.combine(
            local_date,
            datetime.min.time(),
            tzinfo=timezone,
        ).astimezone(UTC)
        range_end = datetime.combine(
            local_date + timedelta(days=1),
            datetime.min.time(),
            tzinfo=timezone,
        ).astimezone(UTC)
        date_filter = "AND starts_at >= :range_start AND starts_at < :range_end"
        date_params = {"range_start": range_start, "range_end": range_end}
        override_filter = "AND local_date = :local_date"
        override_params = {"local_date": local_date}

    weekly_result = await session.execute(
        text(
            """
            SELECT weekday, start_time, end_time
            FROM tutor_weekly_availability
            WHERE tutor_id = :tutor_id
        """
        ),
        {"tutor_id": tutor_id},
    )
    weekly_windows = [
        WeeklyAvailabilityWindow(**dict(row)) for row in weekly_result.mappings().all()
    ]
    override_result = await session.execute(
        text(
            f"""
            SELECT local_date, is_closed, start_time, end_time
            FROM tutor_availability_overrides
            WHERE tutor_id = :tutor_id
              {override_filter}
            ORDER BY local_date, start_time
        """
        ),
        {"tutor_id": tutor_id, **override_params},
    )
    overrides = windows_for_date(
        override_result.mappings().all(),
        timezone_name,
    )
    booking_result = await session.execute(
        text(
            f"""
            SELECT id, starts_at, ends_at
            FROM bookings
            WHERE tutor_id = :tutor_id
              AND (
                    status = 'confirmed'
                    OR (
                        status = 'pending_payment'
                        AND hold_expires_at > now()
                    )
              )
              {date_filter}
        """
        ),
        {"tutor_id": tutor_id, **date_params},
    )
    return [
        row["id"]
        for row in booking_result.mappings().all()
        if not booking_fits_availability(
            starts_at=row["starts_at"],
            ends_at=row["ends_at"],
            timezone_name=timezone_name,
            weekly_windows=weekly_windows,
            date_overrides=overrides,
        )
    ]


@router.get(
    "/tutors/me/availability",
    response_model=WeeklyAvailabilityResponse,
)
async def get_my_weekly_availability(
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    tutor_id = await _get_tutor_id(session, current_user.id)
    result = await session.execute(
        text(
            """
            SELECT weekday, start_time, end_time
            FROM tutor_weekly_availability
            WHERE tutor_id = :tutor_id
            ORDER BY weekday, start_time
        """
        ),
        {"tutor_id": tutor_id},
    )
    return WeeklyAvailabilityResponse(
        timezone=current_user.timezone,
        windows=result.mappings().all(),
    )


@router.put(
    "/tutors/me/availability",
    response_model=WeeklyAvailabilityResponse,
)
async def replace_my_weekly_availability(
    data: WeeklyAvailabilityUpdateRequest,
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    tutor_id = await _get_tutor_id(
        session,
        current_user.id,
        lock=True,
        reject_suspended=True,
    )
    await session.execute(
        text("DELETE FROM tutor_weekly_availability WHERE tutor_id = :tutor_id"),
        {"tutor_id": tutor_id},
    )
    if data.windows:
        await session.execute(
            text(
                """
                INSERT INTO tutor_weekly_availability (
                    tutor_id, weekday, start_time, end_time
                )
                VALUES (
                    :tutor_id, :weekday, :start_time, :end_time
                )
            """
            ),
            [
                {
                    "tutor_id": tutor_id,
                    "weekday": window.weekday,
                    "start_time": window.start_time,
                    "end_time": window.end_time,
                }
                for window in data.windows
            ],
        )
    conflicts = await _find_schedule_conflicts(
        session=session,
        tutor_id=tutor_id,
        timezone_name=current_user.timezone,
    )
    if conflicts:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Availability changes conflict with existing bookings",
                "booking_ids": [str(booking_id) for booking_id in conflicts],
            },
        )
    await session.commit()
    return WeeklyAvailabilityResponse(
        timezone=current_user.timezone,
        windows=data.windows,
    )


@router.get(
    "/tutors/me/availability/exceptions",
    response_model=list[DateOverrideResponse],
)
async def list_my_availability_exceptions(
    start_date: date,
    end_date: date,
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    _check_date_range(start_date, end_date)
    tutor_id = await _get_tutor_id(session, current_user.id)
    result = await session.execute(
        text(
            """
            SELECT local_date, is_closed, start_time, end_time
            FROM tutor_availability_overrides
            WHERE tutor_id = :tutor_id
              AND local_date BETWEEN :start_date AND :end_date
            ORDER BY local_date, start_time
        """
        ),
        {
            "tutor_id": tutor_id,
            "start_date": start_date,
            "end_date": end_date,
        },
    )
    return windows_for_date(result.mappings().all(), current_user.timezone)


@router.put(
    "/tutors/me/availability/exceptions/{local_date}",
    response_model=DateOverrideResponse,
)
async def set_my_availability_exception(
    local_date: date,
    data: DateOverrideUpdateRequest,
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    tutor_id = await _get_tutor_id(
        session,
        current_user.id,
        lock=True,
        reject_suspended=True,
    )
    tutor_timezone = _get_timezone(current_user.timezone)
    today = datetime.now(UTC).astimezone(tutor_timezone).date()
    if local_date < today:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Availability exceptions cannot be set in the past",
        )

    await session.execute(
        text(
            """
            DELETE FROM tutor_availability_overrides
            WHERE tutor_id = :tutor_id AND local_date = :local_date
        """
        ),
        {"tutor_id": tutor_id, "local_date": local_date},
    )
    if data.is_closed:
        await session.execute(
            text(
                """
                INSERT INTO tutor_availability_overrides (
                    tutor_id, local_date, is_closed
                )
                VALUES (:tutor_id, :local_date, TRUE)
            """
            ),
            {"tutor_id": tutor_id, "local_date": local_date},
        )
    else:
        await session.execute(
            text(
                """
                INSERT INTO tutor_availability_overrides (
                    tutor_id, local_date, is_closed, start_time, end_time
                )
                VALUES (
                    :tutor_id, :local_date, FALSE, :start_time, :end_time
                )
            """
            ),
            [
                {
                    "tutor_id": tutor_id,
                    "local_date": local_date,
                    "start_time": window.start_time,
                    "end_time": window.end_time,
                }
                for window in data.windows
            ],
        )
    conflicts = await _find_schedule_conflicts(
        session=session,
        tutor_id=tutor_id,
        timezone_name=current_user.timezone,
        local_date=local_date,
    )
    if conflicts:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Availability exception conflicts with existing bookings",
                "booking_ids": [str(booking_id) for booking_id in conflicts],
            },
        )
    await session.commit()
    return DateOverrideResponse(
        local_date=local_date,
        is_closed=data.is_closed,
        windows=[] if data.is_closed else data.windows,
        timezone=current_user.timezone,
    )


@router.delete(
    "/tutors/me/availability/exceptions/{local_date}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_my_availability_exception(
    local_date: date,
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    tutor_id = await _get_tutor_id(
        session,
        current_user.id,
        lock=True,
        reject_suspended=True,
    )
    result = await session.execute(
        text(
            """
            DELETE FROM tutor_availability_overrides
            WHERE tutor_id = :tutor_id AND local_date = :local_date
            RETURNING id
        """
        ),
        {"tutor_id": tutor_id, "local_date": local_date},
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Availability exception not found",
        )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/tutors/{tutor_id}/slots",
    response_model=TutorSlotSearchResponse,
)
async def search_tutor_slots(
    tutor_id: UUID,
    start_date: date,
    end_date: date,
    duration_minutes: int = Query(
        default=60,
        ge=30,
        le=90,
        description="Lesson duration in minutes: 30, 60, or 90.",
    ),
    session: AsyncSession = Depends(get_db),
):
    _check_date_range(start_date, end_date)
    if duration_minutes not in {30, 60, 90}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="duration_minutes must be 30, 60, or 90",
        )
    tutor = (
        (
            await session.execute(
                text(
                    """
                SELECT u.timezone
                FROM tutors AS t
                JOIN users AS u ON u.id = t.user_id
                WHERE t.id = :tutor_id
                  AND t.status = 'active'
                  AND t.is_published = TRUE
            """
                ),
                {"tutor_id": tutor_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if tutor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published tutor profile not found",
        )
    timezone = _get_timezone(tutor["timezone"])
    now = datetime.now(UTC)
    last_bookable_date = now.astimezone(timezone).date() + timedelta(
        days=settings.BOOKING_HORIZON_DAYS
    )
    if end_date > last_bookable_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Requested dates exceed the booking horizon",
        )

    weekly_result = await session.execute(
        text(
            """
            SELECT weekday, start_time, end_time
            FROM tutor_weekly_availability
            WHERE tutor_id = :tutor_id
            ORDER BY weekday, start_time
        """
        ),
        {"tutor_id": tutor_id},
    )
    override_result = await session.execute(
        text(
            """
            SELECT local_date, is_closed, start_time, end_time
            FROM tutor_availability_overrides
            WHERE tutor_id = :tutor_id
              AND local_date BETWEEN :start_date AND :end_date
            ORDER BY local_date, start_time
        """
        ),
        {
            "tutor_id": tutor_id,
            "start_date": start_date,
            "end_date": end_date,
        },
    )
    date_overrides = windows_for_date(
        override_result.mappings().all(),
        tutor["timezone"],
    )
    bookings_result = await session.execute(
        text(
            """
            SELECT starts_at, tutor_occupied_until
            FROM bookings
            WHERE tutor_id = :tutor_id
              AND (
                    status = 'confirmed'
                    OR (
                        status = 'pending_payment'
                        AND hold_expires_at > now()
                    )
              )
              AND starts_at < :range_end
              AND tutor_occupied_until > :range_start
        """
        ),
        {
            "tutor_id": tutor_id,
            "range_start": datetime.combine(
                start_date,
                datetime.min.time(),
                tzinfo=timezone,
            ).astimezone(UTC),
            "range_end": datetime.combine(
                end_date + timedelta(days=1),
                datetime.min.time(),
                tzinfo=timezone,
            ).astimezone(UTC),
        },
    )
    booked_intervals = [
        (row["starts_at"], row["tutor_occupied_until"])
        for row in bookings_result.mappings().all()
    ]
    slots = generate_candidate_slots(
        weekly_windows=weekly_result.mappings().all(),
        date_overrides=date_overrides,
        start_date=start_date,
        end_date=end_date,
        duration_minutes=duration_minutes,
        timezone_name=tutor["timezone"],
        now=now,
        min_notice_hours=settings.MIN_NOTICE_HOURS,
        horizon_days=settings.BOOKING_HORIZON_DAYS,
        booked_intervals=booked_intervals,
        buffer_minutes=settings.BUFFER_MIN,
        buffer_applies_above_minutes=settings.BUFFER_APPLIES_ABOVE_MIN,
    )
    return TutorSlotSearchResponse(
        tutor_id=tutor_id,
        timezone=tutor["timezone"],
        duration_minutes=duration_minutes,
        slots=slots,
    )
