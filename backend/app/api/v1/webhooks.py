import hashlib
import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db
from app.schemas.payments import PaymentWebhookResponse
from app.services.payments import verify_webhook_signature, webhook_configured
from app.services.refunds import request_booking_refund

router = APIRouter(prefix="/webhooks", tags=["Payment webhooks"])


def _payment_entity(payload: dict):
    try:
        return payload["payload"]["payment"]["entity"]
    except (KeyError, TypeError):
        return None


def _refund_entity(payload: dict):
    try:
        return payload["payload"]["refund"]["entity"]
    except (KeyError, TypeError):
        return None


@router.post(
    "/razorpay",
    response_model=PaymentWebhookResponse,
)
async def handle_razorpay_webhook(
    request: Request,
    session: AsyncSession = Depends(get_db),
    signature: str | None = Header(default=None, alias="X-Razorpay-Signature"),
    event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
):
    if not webhook_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment webhook is not configured",
        )
    if not signature or not verify_webhook_signature(await request.body(), signature):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid payment webhook signature",
        )
    if not event_id or len(event_id) > 255:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid X-Razorpay-Event-Id header is required",
        )

    raw_body = await request.body()
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook body must be valid JSON",
        ) from exc
    event_type = payload.get("event") if isinstance(payload, dict) else None
    if not isinstance(event_type, str) or not event_type or len(event_type) > 255:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook event type is missing",
        )

    event_insert = await session.execute(
        text("""
            INSERT INTO payment_webhook_events (
                provider_event_id, event_type, payload_sha256
            )
            VALUES (:event_id, :event_type, :payload_sha256)
            ON CONFLICT (provider_event_id) DO NOTHING
            RETURNING id
        """),
        {
            "event_id": event_id,
            "event_type": event_type,
            "payload_sha256": hashlib.sha256(raw_body).hexdigest(),
        },
    )
    event_record_id = event_insert.scalar_one_or_none()
    if event_record_id is None:
        await session.rollback()
        return PaymentWebhookResponse()

    outcome = "ignored"
    booking_id = None
    payment_id = None
    refund_request = None
    if event_type == "payment.captured":
        payment = _payment_entity(payload)
        if not isinstance(payment, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Captured payment entity is missing",
            )
        payment_id = payment.get("id")
        order_id = payment.get("order_id")
        if (
            not isinstance(payment_id, str)
            or not payment_id
            or not isinstance(order_id, str)
            or not order_id
            or type(payment.get("amount")) is not int
            or payment["amount"] <= 0
            or payment.get("currency") != "INR"
            or payment.get("status") != "captured"
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Captured payment entity is invalid",
            )

        booking = (
            (
                await session.execute(
                    text("""
                    SELECT id, amount_due_paise, status, payment_status,
                           payment_id, hold_expires_at, cancellation_code
                    FROM bookings
                    WHERE payment_order_id = :order_id
                    FOR UPDATE
                """),
                    {"order_id": order_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if booking is None:
            outcome = "unmatched"
        elif payment["amount"] != booking["amount_due_paise"]:
            outcome = "review_required"
            booking_id = booking["id"]
        elif booking["payment_id"] == payment_id:
            outcome = "duplicate"
            booking_id = booking["id"]
        elif booking["status"] == "pending_payment" and booking[
            "hold_expires_at"
        ] > datetime.now(UTC):
            await session.execute(
                text("""
                    UPDATE bookings
                    SET status = 'confirmed',
                        payment_status = 'paid',
                        payment_id = :payment_id,
                        paid_at = now(),
                        hold_expires_at = NULL,
                        updated_at = now()
                    WHERE id = :booking_id
                """),
                {"payment_id": payment_id, "booking_id": booking["id"]},
            )
            booking_id = booking["id"]
            outcome = "processed"
        elif (
            booking["status"] == "cancelled"
            and booking["cancellation_code"]
            in {"tutor_suspended", "student_cancelled"}
            and booking["payment_id"] == payment_id
            and booking["payment_status"] in {"refund_pending", "refunded"}
        ):
            booking_id = booking["id"]
            outcome = "duplicate"
        elif (
            booking["status"] == "cancelled"
            and booking["cancellation_code"]
            in {"tutor_suspended", "student_cancelled"}
        ):
            await session.execute(
                text("""
                    UPDATE bookings
                    SET payment_status = 'refund_pending',
                        payment_id = :payment_id,
                        paid_at = now(),
                        hold_expires_at = NULL,
                        updated_at = now()
                    WHERE id = :booking_id
                    """),
                {"payment_id": payment_id, "booking_id": booking["id"]},
            )
            booking_id = booking["id"]
            refund_request = (
                booking_id,
                payment_id,
                booking["amount_due_paise"],
            )
            outcome = "processed"
        elif booking["status"] in {"expired", "cancelled"} or (
            booking["status"] == "pending_payment"
            and booking["hold_expires_at"] <= datetime.now(UTC)
        ):
            await session.execute(
                text("""
                    UPDATE bookings
                    SET status = CASE
                            WHEN status = 'pending_payment' THEN 'expired'
                            ELSE status
                        END,
                        payment_status = 'refund_required',
                        payment_id = :payment_id,
                        paid_at = now(),
                        hold_expires_at = NULL,
                        updated_at = now()
                    WHERE id = :booking_id
                """),
                {"payment_id": payment_id, "booking_id": booking["id"]},
            )
            booking_id = booking["id"]
            outcome = "refund_required"
        else:
            booking_id = booking["id"]
            outcome = "review_required"
    elif event_type in {"refund.processed", "refund.failed"}:
        refund = _refund_entity(payload)
        if not isinstance(refund, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Refund entity is missing",
            )
        refund_id = refund.get("id")
        payment_id = refund.get("payment_id")
        if (
            not isinstance(refund_id, str)
            or not refund_id
            or not isinstance(payment_id, str)
            or not payment_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Refund entity is invalid",
            )
        booking = (
            (
                await session.execute(
                    text("""
                        SELECT id, status, payment_status, amount_due_paise,
                               cancellation_code
                        FROM bookings
                        WHERE payment_id = :payment_id
                        FOR UPDATE
                        """),
                    {"payment_id": payment_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if (
            booking is None
            or booking["status"] != "cancelled"
            or booking["cancellation_code"]
            not in {"tutor_suspended", "student_cancelled"}
        ):
            outcome = "unmatched"
        else:
            refund_amount = refund.get("amount")
            refund_status = refund.get("status")
            if (
                type(refund_amount) is not int
                or not 0 < refund_amount <= booking["amount_due_paise"]
                or refund_status
                != ("processed" if event_type == "refund.processed" else "failed")
            ):
                outcome = "review_required"
                booking_id = booking["id"]
            else:
                payment_status = (
                    "refund_pending"
                    if event_type == "refund.processed"
                    else "refund_required"
                )
                await session.execute(
                    text("""
                        UPDATE bookings
                        SET payment_status = :payment_status,
                            refund_id = :refund_id,
                            updated_at = now()
                        WHERE id = :booking_id
                        """),
                    {
                        "payment_status": payment_status,
                        "refund_id": refund_id,
                        "booking_id": booking["id"],
                    },
                )
                booking_id = booking["id"]
                outcome = "processed"
                if event_type == "refund.processed":
                    refund_request = (
                        booking_id,
                        payment_id,
                        booking["amount_due_paise"],
                    )

    await session.execute(
        text("""
            UPDATE payment_webhook_events
            SET booking_id = :booking_id,
                payment_id = :payment_id,
                outcome = :outcome,
                processed_at = now()
            WHERE id = :event_record_id
        """),
        {
            "booking_id": booking_id,
            "payment_id": payment_id,
            "outcome": outcome,
            "event_record_id": event_record_id,
        },
    )
    await session.commit()
    if refund_request is not None:
        await request_booking_refund(
            session,
            booking_id=refund_request[0],
            payment_id=refund_request[1],
            amount_paise=refund_request[2],
        )
    return PaymentWebhookResponse()
