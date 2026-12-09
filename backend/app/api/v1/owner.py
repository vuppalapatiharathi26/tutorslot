from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import CurrentUser, get_db, require_role
from app.schemas.onboarding import (
    ApplicationDecisionRequest,
    ApplicationDecisionResponse,
    TutorApplicationListItem,
)
from app.schemas.owner import (
    OwnerTutorEmailRetryResponse,
    OwnerTutorListItem,
    TutorStatusChangeResponse,
    TutorSuspensionRequest,
)
from app.services.email import deliver_tutor_outbox
from app.services.refunds import request_booking_refund

router = APIRouter(prefix="/owner", tags=["Organization owner"])


@router.get(
    "/tutor-applications",
    response_model=list[TutorApplicationListItem],
)
async def list_tutor_applications(
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text("""
            SELECT
                a.id AS application_id,
                t.id AS tutor_id,
                u.full_name,
                u.email,
                a.submitted_at,
                a.details_snapshot AS details
            FROM tutor_applications AS a
            JOIN tutors AS t ON t.id = a.tutor_id
            JOIN users AS u ON u.id = t.user_id
            JOIN organizations AS o ON o.id = t.org_id
            WHERE a.status = 'pending' AND o.owner_id = :owner_id
            ORDER BY a.submitted_at
        """),
        {"owner_id": current_user.id},
    )
    return [TutorApplicationListItem(**dict(row)) for row in result.mappings().all()]


@router.post(
    "/tutor-applications/{application_id}/decision",
    response_model=ApplicationDecisionResponse,
)
async def decide_tutor_application(
    application_id: UUID,
    data: ApplicationDecisionRequest,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    if data.status == "rejected" and data.decision_note is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A rejection reason of at least 10 characters is required",
        )

    application = (
        (
            await session.execute(
                text("""
                SELECT a.id, a.tutor_id
                FROM tutor_applications AS a
                JOIN tutors AS t ON t.id = a.tutor_id
                JOIN organizations AS o ON o.id = t.org_id
                WHERE a.id = :application_id
                  AND a.status = 'pending'
                  AND o.owner_id = :owner_id
                FOR UPDATE OF a
            """),
                {"application_id": application_id, "owner_id": current_user.id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pending tutor application not found",
        )

    tutor_status = "active" if data.status == "approved" else "rejected"
    await session.execute(
        text("""
            UPDATE tutor_applications
            SET status = :application_status,
                decided_by = :owner_id,
                decided_at = now(),
                decision_note = :decision_note
            WHERE id = :application_id
        """),
        {
            "application_status": data.status,
            "owner_id": current_user.id,
            "decision_note": data.decision_note,
            "application_id": application_id,
        },
    )
    await session.execute(
        text("""
            UPDATE tutors
            SET status = :tutor_status,
                status_reason = :status_reason,
                is_published = CASE
                    WHEN :tutor_status = 'rejected' THEN FALSE
                    ELSE is_published
                END
            WHERE id = :tutor_id
        """),
        {
            "tutor_status": tutor_status,
            "status_reason": data.decision_note if tutor_status == "rejected" else None,
            "tutor_id": application["tutor_id"],
        },
    )
    await session.commit()

    return ApplicationDecisionResponse(
        application_id=application_id,
        application_status=data.status,
        tutor_status=tutor_status,
    )


@router.get("/tutors", response_model=list[OwnerTutorListItem])
async def list_owned_tutors(
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text("""
            SELECT
                t.id AS tutor_id,
                u.full_name,
                u.email,
                t.status AS tutor_status,
                t.is_published,
                (
                    SELECT count(*)
                    FROM bookings AS b
                    WHERE b.tutor_id = t.id
                      AND b.cancellation_code IN ('tutor_suspended', 'student_cancelled')
                      AND (
                          b.payment_status = 'refund_required'
                          OR (
                              b.payment_status = 'refund_pending'
                              AND b.refund_id IS NULL
                          )
                      )
                ) AS pending_refunds,
                (
                    SELECT count(*)
                    FROM email_outbox AS e
                    WHERE e.tutor_id = t.id
                      AND e.status IN ('pending', 'failed')
                ) AS pending_emails
            FROM tutors AS t
            JOIN users AS u ON u.id = t.user_id
            JOIN organizations AS o ON o.id = t.org_id
            WHERE o.owner_id = :owner_id
            ORDER BY u.full_name, t.id
            """),
        {"owner_id": current_user.id},
    )
    return [OwnerTutorListItem(**dict(row)) for row in result.mappings().all()]


async def _get_owned_tutor(
    session: AsyncSession,
    *,
    tutor_id: UUID,
    owner_id: UUID,
    lock: bool = False,
):
    lock_clause = "FOR UPDATE OF t" if lock else ""
    result = await session.execute(
        text(f"""
            SELECT t.id, t.status, t.is_published, t.status_reason,
                   u.full_name, u.email
            FROM tutors AS t
            JOIN users AS u ON u.id = t.user_id
            JOIN organizations AS o ON o.id = t.org_id
            WHERE t.id = :tutor_id AND o.owner_id = :owner_id
            {lock_clause}
            """),
        {"tutor_id": tutor_id, "owner_id": owner_id},
    )
    tutor = result.mappings().one_or_none()
    if tutor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tutor not found in your organization",
        )
    return tutor


async def _insert_email(
    session: AsyncSession,
    *,
    tutor_id: UUID,
    booking_id: UUID | None,
    dedupe_key: str,
    notification_type: str,
    recipient: str,
    subject: str,
    body: str,
):
    await session.execute(
        text("""
            INSERT INTO email_outbox (
                tutor_id, booking_id, dedupe_key, notification_type,
                recipient_email, subject, body
            )
            VALUES (
                :tutor_id, :booking_id, :dedupe_key, :notification_type,
                :recipient_email, :subject, :body
            )
            ON CONFLICT (dedupe_key) DO NOTHING
            """),
        {
            "tutor_id": tutor_id,
            "booking_id": booking_id,
            "dedupe_key": dedupe_key,
            "notification_type": notification_type,
            "recipient_email": recipient,
            "subject": subject,
            "body": body,
        },
    )


@router.post(
    "/tutors/{tutor_id}/suspend",
    response_model=TutorStatusChangeResponse,
)
async def suspend_tutor(
    tutor_id: UUID,
    data: TutorSuspensionRequest,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    tutor = await _get_owned_tutor(
        session,
        tutor_id=tutor_id,
        owner_id=current_user.id,
        lock=True,
    )
    if tutor["status"] not in {"active", "suspended"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an active tutor can be suspended",
        )

    cancelled_lessons = 0
    released_holds = 0
    refunds_requested = 0
    refunds_failed = 0
    if tutor["status"] == "active":
        await session.execute(
            text("""
                UPDATE tutors
                SET status = 'suspended',
                    is_published = FALSE,
                    status_reason = :reason
                WHERE id = :tutor_id
                """),
            {"reason": data.reason, "tutor_id": tutor_id},
        )
        bookings_result = await session.execute(
            text("""
                SELECT b.id, b.starts_at, b.amount_due_paise,
                       b.payment_status, b.payment_id,
                       u.full_name AS student_name, u.email AS student_email
                FROM bookings AS b
                JOIN users AS u ON u.id = b.student_id
                WHERE b.tutor_id = :tutor_id
                  AND b.status = 'confirmed'
                  AND b.starts_at > now()
                ORDER BY b.starts_at, b.id
                FOR UPDATE OF b
                """),
            {"tutor_id": tutor_id},
        )
        future_bookings = [dict(row) for row in bookings_result.mappings().all()]
        for booking in future_bookings:
            await session.execute(
                text("""
                    UPDATE bookings
                    SET status = 'cancelled',
                        cancellation_reason = :reason,
                        cancellation_code = 'tutor_suspended',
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
                {
                    "reason": data.reason,
                    "booking_id": booking["id"],
                },
            )
        cancelled_lessons = len(future_bookings)

        holds_result = await session.execute(
            text("""
                UPDATE bookings
                SET status = 'cancelled',
                    cancellation_reason = :reason,
                    cancellation_code = 'tutor_suspended',
                    hold_expires_at = NULL,
                    updated_at = now()
                WHERE tutor_id = :tutor_id
                  AND status = 'pending_payment'
                RETURNING id
                """),
            {"reason": data.reason, "tutor_id": tutor_id},
        )
        released_holds = len(holds_result.mappings().all())

        suspension_event_id = uuid4()
        await _insert_email(
            session,
            tutor_id=tutor_id,
            booking_id=None,
            dedupe_key=f"tutor-suspended:{tutor_id}:{suspension_event_id}",
            notification_type="tutor_suspended",
            recipient=tutor["email"],
            subject="Your TutorSlot tutor account has been suspended",
            body=(
                f"Hello {tutor['full_name']},\n\n"
                "Your tutor account has been suspended by your organization owner. "
                "Your public profile is hidden and no new bookings can be made.\n\n"
                f"Reason: {data.reason}\n\n"
                "Contact your organization owner if you believe this was a mistake."
            ),
        )
        for booking in future_bookings:
            if booking["payment_status"] == "paid" and booking["payment_id"]:
                refund_message = (
                    "TutorSlot is requesting a full refund through Razorpay. "
                    "Your bank or payment provider may take additional time to post it. "
                    "Check your TutorSlot dashboard for the latest refund status."
                )
            elif booking["payment_status"] == "paid":
                refund_message = (
                    "The full refund needs follow-up from the organization owner. "
                    "Check your TutorSlot dashboard for updates."
                )
            else:
                refund_message = (
                    "No payment was recorded for this lesson, so no refund is due."
                )
            await _insert_email(
                session,
                tutor_id=tutor_id,
                booking_id=booking["id"],
                dedupe_key=f"booking-cancelled:{booking['id']}",
                notification_type="booking_cancelled",
                recipient=booking["student_email"],
                subject="Your TutorSlot lesson has been cancelled",
                body=(
                    f"Hello {booking['student_name']},\n\n"
                    "Your upcoming lesson has been cancelled because the tutor "
                    "account was suspended by the organization owner.\n\n"
                    f"Lesson time (UTC): {booking['starts_at'].isoformat()}\n"
                    f"Reason: {data.reason}\n\n"
                    f"{refund_message}\n\n"
                    "You can sign in to TutorSlot to find another tutor."
                ),
            )
        await session.commit()

        for booking in future_bookings:
            payment_status = booking["payment_status"]
            if payment_status == "paid" and booking["payment_id"]:
                payment_status = await request_booking_refund(
                    session,
                    booking_id=booking["id"],
                    payment_id=booking["payment_id"],
                    amount_paise=booking["amount_due_paise"],
                )
                refunds_requested += 1
            elif payment_status == "paid":
                payment_status = "refund_required"
                await session.execute(
                    text("""
                        UPDATE bookings
                        SET payment_status = 'refund_required',
                            updated_at = now()
                        WHERE id = :booking_id
                        """),
                    {"booking_id": booking["id"]},
                )
                await session.commit()
            if payment_status == "refund_required":
                refunds_failed += 1

    email_result = await deliver_tutor_outbox(session, tutor_id)
    remaining_refunds = await session.execute(
        text("""
            SELECT count(*)
            FROM bookings
            WHERE tutor_id = :tutor_id
              AND cancellation_code IN ('tutor_suspended', 'student_cancelled')
              AND payment_status = 'refund_required'
            """),
        {"tutor_id": tutor_id},
    )
    refunds_failed = max(
        refunds_failed,
        int(remaining_refunds.scalar_one()),
    )
    return TutorStatusChangeResponse(
        tutor_id=tutor_id,
        tutor_status="suspended",
        is_published=False,
        cancelled_lessons=cancelled_lessons,
        released_holds=released_holds,
        refunds_requested=refunds_requested,
        refunds_failed=refunds_failed,
        emails_sent=email_result["sent"],
        emails_failed=email_result["failed"],
    )


@router.post(
    "/tutors/{tutor_id}/reinstate",
    response_model=TutorStatusChangeResponse,
)
async def reinstate_tutor(
    tutor_id: UUID,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    tutor = await _get_owned_tutor(
        session,
        tutor_id=tutor_id,
        owner_id=current_user.id,
        lock=True,
    )
    if tutor["status"] != "suspended":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tutor is not suspended",
        )
    await session.execute(
        text("""
            UPDATE tutors
            SET status = 'active',
                is_published = FALSE,
                status_reason = NULL
            WHERE id = :tutor_id
            """),
        {"tutor_id": tutor_id},
    )
    await session.commit()
    return TutorStatusChangeResponse(
        tutor_id=tutor_id,
        tutor_status="active",
        is_published=False,
    )


@router.post(
    "/tutors/{tutor_id}/refunds/retry",
    response_model=TutorStatusChangeResponse,
)
async def retry_tutor_refunds(
    tutor_id: UUID,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    tutor = await _get_owned_tutor(
        session,
        tutor_id=tutor_id,
        owner_id=current_user.id,
    )
    if tutor["status"] not in {"active", "suspended"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Refund retry is only available for active or suspended tutors",
        )
    result = await session.execute(
        text("""
            SELECT id, payment_id, amount_due_paise
            FROM bookings
            WHERE tutor_id = :tutor_id
              AND status = 'cancelled'
              AND cancellation_code IN ('tutor_suspended', 'student_cancelled')
              AND (
                  payment_status = 'refund_required'
                  OR (payment_status = 'refund_pending' AND refund_id IS NULL)
              )
              AND payment_id IS NOT NULL
            ORDER BY starts_at, id
            FOR UPDATE
            """),
        {"tutor_id": tutor_id},
    )
    bookings = [dict(row) for row in result.mappings().all()]
    for booking in bookings:
        await session.execute(
            text("""
                UPDATE bookings
                SET payment_status = 'refund_pending',
                    updated_at = now()
                WHERE id = :booking_id
                """),
            {"booking_id": booking["id"]},
        )
        await session.commit()
        booking["payment_status"] = await request_booking_refund(
            session,
            booking_id=booking["id"],
            payment_id=booking["payment_id"],
            amount_paise=booking["amount_due_paise"],
        )
    failed = sum(booking["payment_status"] == "refund_required" for booking in bookings)
    return TutorStatusChangeResponse(
        tutor_id=tutor_id,
        tutor_status=tutor["status"],
        is_published=tutor["is_published"],
        refunds_requested=len(bookings),
        refunds_failed=failed,
    )


@router.post(
    "/tutors/{tutor_id}/notifications/retry",
    response_model=OwnerTutorEmailRetryResponse,
)
async def retry_tutor_notifications(
    tutor_id: UUID,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    await _get_owned_tutor(
        session,
        tutor_id=tutor_id,
        owner_id=current_user.id,
    )
    await session.execute(
        text("""
            UPDATE email_outbox
            SET status = 'pending'
            WHERE tutor_id = :tutor_id AND status = 'failed'
            """),
        {"tutor_id": tutor_id},
    )
    await session.commit()
    result = await deliver_tutor_outbox(session, tutor_id)
    return OwnerTutorEmailRetryResponse(**result)
