from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import CurrentUser, get_db, require_role
from app.schemas.bookings import (
    BookingAttendanceResponse,
    BookingCancellationResponse,
    BookingHoldRequest,
    BookingListResponse,
    BookingResponse,
)
from app.services.booking_service import (
    booking_hold_expiry,
    booking_request_hash,
    lesson_price_paise,
)
from app.services.email import deliver_tutor_outbox
from app.services.refunds import request_booking_refund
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
    attendance_status,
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

    total_result = await session.execute(
        text(f"SELECT count(*) FROM bookings WHERE {owner_filter}"),
        {parameter_name: owner_id},
    )
    total = int(total_result.scalar_one())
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
        bookings=[BookingResponse(**dict(row)) for row in result.mappings().all()],
        total=total,
    )


@router.post(
    "/{booking_id}/cancel",
    response_model=BookingCancellationResponse,
)
async def cancel_my_booking(
    booking_id: UUID,
    current_user: CurrentUser = Depends(require_role("student")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text("""
            SELECT b.id, b.tutor_id, b.starts_at, b.ends_at, b.status,
                   b.payment_status, b.payment_id, b.amount_due_paise,
                   b.hold_expires_at, student.full_name AS student_name,
                   student.email AS student_email,
                   tutor_user.full_name AS tutor_name,
                   tutor_user.email AS tutor_email
            FROM bookings AS b
            JOIN users AS student ON student.id = b.student_id
            JOIN tutors AS tutor ON tutor.id = b.tutor_id
            JOIN users AS tutor_user ON tutor_user.id = tutor.user_id
            WHERE b.id = :booking_id
              AND b.student_id = :student_id
            FOR UPDATE OF b
            """),
        {"booking_id": booking_id, "student_id": current_user.id},
    )
    booking = result.mappings().one_or_none()
    if booking is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found",
        )

    now = datetime.now(UTC)
    if booking["status"] == "pending_payment":
        if booking["hold_expires_at"] is None or booking["hold_expires_at"] <= now:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This payment hold has expired and cannot be cancelled",
            )
    elif booking["status"] == "confirmed":
        if booking["starts_at"] - now < timedelta(hours=24):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Lessons can only be cancelled at least 24 hours before they start",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only upcoming lessons or active payment holds can be cancelled",
        )

    was_confirmed = booking["status"] == "confirmed"
    await session.execute(
        text("""
            UPDATE bookings
            SET status = 'cancelled',
                cancellation_reason = 'Cancelled by student',
                cancellation_code = 'student_cancelled',
                payment_status = CASE
                    WHEN payment_status = 'paid' AND payment_id IS NOT NULL
                        THEN 'refund_pending'
                    WHEN payment_status = 'paid'
                        THEN 'refund_required'
                    ELSE payment_status
                END,
                hold_expires_at = NULL,
                updated_at = now()
            WHERE id = :booking_id
            """),
        {"booking_id": booking_id},
    )
    await session.commit()

    payment_status = booking["payment_status"]
    if was_confirmed and payment_status == "paid":
        if booking["payment_id"]:
            payment_status = await request_booking_refund(
                session,
                booking_id=booking_id,
                payment_id=booking["payment_id"],
                amount_paise=booking["amount_due_paise"],
            )
        else:
            await session.execute(
                text("""
                    UPDATE bookings
                    SET payment_status = 'refund_required',
                        updated_at = now()
                    WHERE id = :booking_id
                    """),
                {"booking_id": booking_id},
            )
            await session.commit()
            payment_status = "refund_required"

    email_result = {"sent": 0, "failed": 0}
    if was_confirmed:
        refund_note = {
            "refund_pending": "A full refund has been requested through Razorpay. "
            "Your bank may take additional time to post it.",
            "refunded": "The full refund has been processed.",
            "refund_required": "The full refund needs follow-up from the "
            "organization owner. Check your TutorSlot dashboard for updates.",
        }.get(payment_status, "No captured payment was recorded for this lesson.")
        lesson_time = booking["starts_at"].isoformat()
        notifications = (
            (
                "student",
                booking["student_email"],
                "Your TutorSlot lesson cancellation",
                (
                    f"Hello {booking['student_name']},\n\n"
                    "Your lesson has been cancelled at your request.\n"
                    f"Lesson time (UTC): {lesson_time}\n\n"
                    f"{refund_note}"
                ),
            ),
            (
                "tutor",
                booking["tutor_email"],
                "A TutorSlot lesson was cancelled",
                (
                    f"Hello {booking['tutor_name']},\n\n"
                    "The student cancelled this lesson.\n"
                    f"Lesson time (UTC): {lesson_time}"
                ),
            ),
        )
        for recipient_role, recipient, subject, body in notifications:
            await session.execute(
                text("""
                    INSERT INTO email_outbox (
                        tutor_id, booking_id, dedupe_key, notification_type,
                        recipient_email, subject, body
                    )
                    VALUES (
                        :tutor_id, :booking_id, :dedupe_key, 'student_cancelled',
                        :recipient_email, :subject, :body
                    )
                    ON CONFLICT (dedupe_key) DO NOTHING
                    """),
                {
                    "tutor_id": booking["tutor_id"],
                    "booking_id": booking_id,
                    "dedupe_key": f"student-cancelled:{booking_id}:{recipient_role}",
                    "recipient_email": recipient,
                    "subject": subject,
                    "body": body,
                },
            )
        await session.commit()
        email_result = await deliver_tutor_outbox(session, booking["tutor_id"])

    return BookingCancellationResponse(
        booking_id=booking_id,
        booking_status="cancelled",
        payment_status=payment_status,
        emails_sent=email_result["sent"],
        emails_failed=email_result["failed"],
    )


@router.post(
    "/{booking_id}/student-missed",
    response_model=BookingAttendanceResponse,
)
async def mark_student_missed(
    booking_id: UUID,
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text("""
            SELECT b.id, b.tutor_id, b.student_id, b.starts_at, b.ends_at,
                   b.status, b.attendance_status,
                   student.full_name AS student_name,
                   student.email AS student_email,
                   tutor_user.full_name AS tutor_name,
                   tutor_user.email AS tutor_email
            FROM bookings AS b
            JOIN tutors AS tutor ON tutor.id = b.tutor_id
            JOIN users AS tutor_user ON tutor_user.id = tutor.user_id
            JOIN users AS student ON student.id = b.student_id
            WHERE b.id = :booking_id
              AND tutor.user_id = :tutor_user_id
            FOR UPDATE OF b
            """),
        {"booking_id": booking_id, "tutor_user_id": current_user.id},
    )
    booking = result.mappings().one_or_none()
    if booking is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found",
        )
    if booking["status"] != "confirmed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only confirmed lessons can be marked as missed",
        )
    if booking["attendance_status"] != "not_recorded":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Attendance has already been recorded",
        )
    if booking["ends_at"] > datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A lesson can only be marked as missed after it ends",
        )

    await session.execute(
        text("""
            UPDATE bookings
            SET attendance_status = 'student_missed',
                updated_at = now()
            WHERE id = :booking_id
            """),
        {"booking_id": booking_id},
    )
    lesson_time = booking["starts_at"].isoformat()
    notifications = (
        (
            "student",
            booking["student_email"],
            "TutorSlot lesson attendance update",
            (
                f"Hello {booking['student_name']},\n\n"
                "Your tutor recorded that you missed the following lesson:\n"
                f"Lesson time (UTC): {lesson_time}\n\n"
                "This is an attendance record only and does not change your payment "
                "or refund. If you think this was recorded incorrectly, please "
                "contact your tutor."
            ),
        ),
        (
            "tutor",
            booking["tutor_email"],
            "TutorSlot student no-show recorded",
            (
                f"Hello {booking['tutor_name']},\n\n"
                "You recorded that the student missed the following lesson:\n"
                f"Lesson time (UTC): {lesson_time}\n\n"
                "This is an attendance record only and does not change payment "
                "or refund."
            ),
        ),
    )
    for recipient_role, recipient, subject, body in notifications:
        await session.execute(
            text("""
                INSERT INTO email_outbox (
                    tutor_id, booking_id, dedupe_key, notification_type,
                    recipient_email, subject, body
                )
                VALUES (
                    :tutor_id, :booking_id, :dedupe_key, 'student_missed',
                    :recipient_email, :subject, :body
                )
                ON CONFLICT (dedupe_key) DO NOTHING
                """),
            {
                "tutor_id": booking["tutor_id"],
                "booking_id": booking_id,
                "dedupe_key": f"student-missed:{booking_id}:{recipient_role}",
                "recipient_email": recipient,
                "subject": subject,
                "body": body,
            },
        )
    await session.commit()

    email_result = await deliver_tutor_outbox(session, booking["tutor_id"])
    return BookingAttendanceResponse(
        booking_id=booking_id,
        attendance_status="student_missed",
        emails_sent=email_result["sent"],
        emails_failed=email_result["failed"],
    )
