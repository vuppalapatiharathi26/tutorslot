from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class PaymentOrderResponse(BaseModel):
    booking_id: UUID
    order_id: str
    key_id: str
    amount_paise: int
    currency: Literal["INR"] = "INR"
    hold_expires_at: datetime


class CheckoutPaymentVerificationRequest(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str


class CheckoutPaymentVerificationResponse(BaseModel):
    booking_id: UUID
    booking_status: Literal["pending_payment", "confirmed", "expired", "cancelled"]
    payment_status: Literal[
        "unpaid",
        "order_created",
        "paid",
        "refund_required",
        "refund_pending",
        "refunded",
    ]
    outcome: Literal["pending", "confirmed", "expired", "refund_review"]


class PaymentWebhookResponse(BaseModel):
    received: bool = True


class PaymentReviewItem(BaseModel):
    event_id: str
    event_type: str
    booking_id: UUID | None
    payment_id: str | None
    outcome: Literal["refund_required", "review_required", "unmatched"]
    received_at: datetime
    student_email: str | None
