from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import CurrentUser, get_db, require_role
from app.schemas.bookings import (
    BookingHoldRequest,
    BookingListResponse,
    BookingResponse,
)
from app.services.booking_service import (
    booking_hold_expiry,
    booking_request_hash,
    lesson_price_paise,
)
from app.services.slots import generate_candidate_slots, windows_for_date

router = APIRouter(prefix="/bookings", tags=["Bookings"])

BOOKING_COLUMNS = """
    id,
    tutor_id,
    student_id,
    starts_at,
    ends_at,
    duration_minutes,
    hourly_rate_paise,
    amount_due_paise,
    status,
    payment_status,
    cancellation_reason,
    hold_expires_at,
    created_at
"""


def _database_error_code(exc: IntegrityError) -> str | None:
    return getattr(exc.orig, "sqlstate", None) or getattr(
        getattr(exc.orig, "__cause__", None),
        "sqlstate",
        None,
    )


@router.post(
    "/holds",
    response_model=BookingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_booking_hold(
    data: BookingHoldRequest,
    idempotency_key: str = Header(
        min_length=8,
        max_length=128,
        alias="Idempotency-Key",
    ),
    current_user: CurrentUser = Depends(require_role("student")),
    session: AsyncSession = Depends(get_db),
):
    starts_at = data.starts_at.astimezone(UTC)
    ends_at = starts_at + timedelta(minutes=data.duration_minutes)
    request_hash = booking_request_hash(data)

    tutor = (
        (
            await session.execute(
                text(
                    """
                SELECT t.id, t.status, t.is_published, t.hourly_rate_paise,
                       u.timezone
                FROM tutors AS t
                JOIN users AS u ON u.id = t.user_id
                WHERE t.id = :tutor_id
                FOR UPDATE OF t
            """
                ),
                {"tutor_id": data.tutor_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if tutor is None or tutor["status"] != "active" or not tutor["is_published"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published tutor profile not found",
        )

    existing = (
        (
            await session.execute(
                text(
                    f"""
                SELECT {BOOKING_COLUMNS}, request_hash
                FROM bookings
                WHERE student_id = :student_id
                  AND idempotency_key = :idempotency_key
            """
                ),
                {
                    "student_id": current_user.id,
                    "idempotency_key": idempotency_key,
                },
            )
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if existing["request_hash"] != request_hash:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used for a different request",
            )
        return BookingResponse(**dict(existing))

    now = datetime.now(UTC)
    await session.execute(
        text(
            """
            UPDATE bookings
            SET status = 'expired',
                updated_at = now()
            WHERE status = 'pending_payment'
              AND hold_expires_at <= now()
              AND (tutor_id = :tutor_id OR student_id = :student_id)
        """
        ),
        {"tutor_id": data.tutor_id, "student_id": current_user.id},
    )

    tutor_timezone = ZoneInfo(tutor["timezone"])
    local_starts_at = starts_at.astimezone(tutor_timezone)
    local_date = local_starts_at.date()
    weekly_result = await session.execute(
        text(
            """
            SELECT weekday, start_time, end_time
            FROM tutor_weekly_availability
            WHERE tutor_id = :tutor_id
            ORDER BY weekday, start_time
        """
        ),
        {"tutor_id": data.tutor_id},
    )
    overrides_result = await session.execute(
        text(
            """
            SELECT local_date, is_closed, start_time, end_time
            FROM tutor_availability_overrides
            WHERE tutor_id = :tutor_id
              AND local_date = :local_date
            ORDER BY start_time
        """
        ),
        {"tutor_id": data.tutor_id, "local_date": local_date},
    )
    overrides = windows_for_date(
        overrides_result.mappings().all(),
        tutor["timezone"],
    )
    candidates = generate_candidate_slots(
        weekly_windows=weekly_result.mappings().all(),
        date_overrides=overrides,
        start_date=local_date,
        end_date=local_date,
        duration_minutes=data.duration_minutes,
        timezone_name=tutor["timezone"],
        now=now,
        min_notice_hours=settings.MIN_NOTICE_HOURS,
        horizon_days=settings.BOOKING_HORIZON_DAYS,
    )
    if not any(slot.starts_at == starts_at for slot in candidates):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Requested time is not currently available",
        )

    buffer_minutes = (
        settings.BUFFER_MIN
        if data.duration_minutes > settings.BUFFER_APPLIES_ABOVE_MIN
        else 0
    )
    amount_due_paise = lesson_price_paise(
        tutor["hourly_rate_paise"],
        data.duration_minutes,
    )
    hold_expires_at = booking_hold_expiry(now, settings.HOLD_MINUTES)
    try:
        result = await session.execute(
            text(
                f"""
                INSERT INTO bookings (
                    tutor_id,
                    student_id,
                    starts_at,
                    ends_at,
                    tutor_occupied_until,
                    duration_minutes,
                    hourly_rate_paise,
                    amount_due_paise,
                    tutor_buffer_minutes,
                    status,
                    hold_expires_at,
                    idempotency_key,
                    request_hash
                )
                VALUES (
                    :tutor_id,
                    :student_id,
                    :starts_at,
                    :ends_at,
                    :tutor_occupied_until,
                    :duration_minutes,
                    :hourly_rate_paise,
                    :amount_due_paise,
                    :tutor_buffer_minutes,
                    'pending_payment',
                    :hold_expires_at,
                    :idempotency_key,
                    :request_hash
                )
                ON CONFLICT (student_id, idempotency_key) DO NOTHING
                RETURNING {BOOKING_COLUMNS}
            """
            ),
            {
                "tutor_id": tutor["id"],
                "student_id": current_user.id,
                "starts_at": starts_at,
                "ends_at": ends_at,
                "tutor_occupied_until": ends_at + timedelta(minutes=buffer_minutes),
                "duration_minutes": data.duration_minutes,
                "hourly_rate_paise": tutor["hourly_rate_paise"],
                "amount_due_paise": amount_due_paise,
                "tutor_buffer_minutes": buffer_minutes,
                "hold_expires_at": hold_expires_at,
                "idempotency_key": idempotency_key,
                "request_hash": request_hash,
            },
        )
        booking = result.mappings().one_or_none()
        if booking is None:
            booking = (
                (
                    await session.execute(
                        text(
                            f"""
                        SELECT {BOOKING_COLUMNS}, request_hash
                        FROM bookings
                        WHERE student_id = :student_id
                          AND idempotency_key = :idempotency_key
                    """
                        ),
                        {
                            "student_id": current_user.id,
                            "idempotency_key": idempotency_key,
                        },
                    )
                )
                .mappings()
                .one()
            )
            if booking["request_hash"] != request_hash:
                await session.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key was already used for a different request",
                )
        await session.commit()
        return BookingResponse(**dict(booking))
    except IntegrityError as exc:
        await session.rollback()
        if _database_error_code(exc) == "23P01":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Requested time was just booked",
            ) from exc
        raise


@router.get("/me", response_model=BookingListResponse)
async def list_my_bookings(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_role("student", "tutor")),
    session: AsyncSession = Depends(get_db),
):
    if current_user.role == "student":
        owner_filter = "student_id = :user_id"
        owner_id = current_user.id
    else:
        owner_id = (
            await session.execute(
                text("SELECT id FROM tutors WHERE user_id = :user_id"),
                {"user_id": current_user.id},
            )
        ).scalar_one_or_none()
        if owner_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tutor profile not found",
            )
        owner_filter = "tutor_id = :tutor_id"

    parameter_name = "user_id" if current_user.role == "student" else "tutor_id"
    await session.execute(
        text(
            f"""
            UPDATE bookings
            SET status = 'expired',
                updated_at = now()
            WHERE status = 'pending_payment'
              AND hold_expires_at <= now()
              AND {owner_filter}
        """
        ),
        {parameter_name: owner_id},
    )
    await session.commit()

    result = await session.execute(
        text(
            f"""
            SELECT {BOOKING_COLUMNS}
            FROM bookings
            WHERE {owner_filter}
            ORDER BY starts_at DESC, id
            LIMIT :limit OFFSET :offset
        """
        ),
        {
            parameter_name: owner_id,
            "limit": limit,
            "offset": offset,
        },
    )
    return BookingListResponse(
        bookings=[BookingResponse(**dict(row)) for row in result.mappings().all()]
    )
