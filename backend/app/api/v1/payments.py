from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import CurrentUser, get_db, require_role
from app.schemas.payments import PaymentOrderResponse, PaymentReviewItem
from app.services.payments import (
    PaymentProviderError,
    create_razorpay_order,
    payment_provider_configured,
)

router = APIRouter(prefix="/bookings", tags=["Payments"])
owner_router = APIRouter(prefix="/owner/payments", tags=["Payment operations"])


@router.post(
    "/{booking_id}/payment-order",
    response_model=PaymentOrderResponse,
)
async def create_booking_payment_order(
    booking_id: UUID,
    current_user: CurrentUser = Depends(require_role("student")),
    session: AsyncSession = Depends(get_db),
):
    booking = (
        (
            await session.execute(
                text(
                    """
                SELECT id, amount_due_paise, status, payment_status,
                       payment_order_id, hold_expires_at
                FROM bookings
                WHERE id = :booking_id AND student_id = :student_id
                FOR UPDATE
            """
                ),
                {"booking_id": booking_id, "student_id": current_user.id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if booking is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found",
        )
    if booking["status"] != "pending_payment":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Booking is not awaiting payment",
        )
    if booking["hold_expires_at"] is None or booking[
        "hold_expires_at"
    ] <= await session.scalar(text("SELECT now()")):
        await session.execute(
            text(
                """
                UPDATE bookings
                SET status = 'expired', updated_at = now()
                WHERE id = :booking_id AND status = 'pending_payment'
            """
            ),
            {"booking_id": booking_id},
        )
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Booking payment hold has expired",
        )
    if not payment_provider_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment provider is not configured",
        )

    order_id = booking["payment_order_id"]
    if order_id is None:
        try:
            order_id = await create_razorpay_order(
                booking_id=booking_id,
                amount_paise=booking["amount_due_paise"],
            )
        except PaymentProviderError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not create payment order; retry before the hold expires",
            ) from exc
        await session.execute(
            text(
                """
                UPDATE bookings
                SET payment_order_id = :order_id,
                    payment_status = 'order_created',
                    updated_at = now()
                WHERE id = :booking_id
            """
            ),
            {"order_id": order_id, "booking_id": booking_id},
        )
        await session.commit()

    return PaymentOrderResponse(
        booking_id=booking["id"],
        order_id=order_id,
        key_id=settings.RAZORPAY_KEY_ID,
        amount_paise=booking["amount_due_paise"],
        hold_expires_at=booking["hold_expires_at"],
    )


@owner_router.get("/review", response_model=list[PaymentReviewItem])
async def list_payment_events_requiring_review(
    limit: int = 50,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    if limit < 1 or limit > 100:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="limit must be between 1 and 100",
        )
    result = await session.execute(
        text(
            """
            SELECT
                e.provider_event_id AS event_id,
                e.event_type,
                e.booking_id,
                e.payment_id,
                e.outcome,
                e.received_at,
                u.email AS student_email
            FROM payment_webhook_events AS e
            LEFT JOIN bookings AS b ON b.id = e.booking_id
            LEFT JOIN users AS u ON u.id = b.student_id
            WHERE e.outcome IN ('refund_required', 'review_required', 'unmatched')
            ORDER BY e.received_at DESC
            LIMIT :limit
        """
        ),
        {"limit": limit},
    )
    return [PaymentReviewItem(**dict(row)) for row in result.mappings().all()]
