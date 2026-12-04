import hashlib
import hmac
from dataclasses import dataclass
from uuid import UUID

import httpx

from app.core.config import settings

RAZORPAY_ORDERS_URL = "https://api.razorpay.com/v1/orders"
RAZORPAY_PAYMENTS_URL = "https://api.razorpay.com/v1/payments"


class PaymentProviderError(Exception):
    pass


@dataclass(frozen=True)
class RazorpayPayment:
    payment_id: str
    order_id: str
    amount_paise: int
    currency: str
    status: str


@dataclass(frozen=True)
class RazorpayRefund:
    refund_id: str
    payment_id: str
    amount_paise: int
    status: str


def payment_provider_configured() -> bool:
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)


def webhook_configured() -> bool:
    return bool(settings.RAZORPAY_WEBHOOK_SECRET)


def verify_webhook_signature(payload: bytes, signature: str) -> bool:
    if not webhook_configured():
        return False
    expected = hmac.new(
        settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_checkout_signature(
    *,
    order_id: str,
    payment_id: str,
    signature: str,
) -> bool:
    if not payment_provider_configured():
        return False
    message = f"{order_id}|{payment_id}".encode("utf-8")
    expected = hmac.new(
        settings.RAZORPAY_KEY_SECRET.encode("utf-8"),
        message,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


async def fetch_razorpay_payment(payment_id: str) -> RazorpayPayment:
    if not payment_provider_configured():
        raise PaymentProviderError("Razorpay credentials are not configured")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"{RAZORPAY_PAYMENTS_URL}/{payment_id}",
                auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            )
            response.raise_for_status()
            provider_payment = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise PaymentProviderError("Could not verify payment with Razorpay") from exc

    if not isinstance(provider_payment, dict):
        raise PaymentProviderError("Razorpay returned an invalid payment response")

    provider_id = provider_payment.get("id")
    order_id = provider_payment.get("order_id")
    amount = provider_payment.get("amount")
    currency = provider_payment.get("currency")
    payment_status = provider_payment.get("status")
    if (
        not isinstance(provider_id, str)
        or not isinstance(order_id, str)
        or type(amount) is not int
        or not isinstance(currency, str)
        or not isinstance(payment_status, str)
    ):
        raise PaymentProviderError("Razorpay returned an incomplete payment response")

    return RazorpayPayment(
        payment_id=provider_id,
        order_id=order_id,
        amount_paise=amount,
        currency=currency,
        status=payment_status,
    )


async def create_razorpay_order(
    *,
    booking_id: UUID,
    amount_paise: int,
) -> str:
    if not payment_provider_configured():
        raise PaymentProviderError("Razorpay credentials are not configured")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                RAZORPAY_ORDERS_URL,
                auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                json={
                    "amount": amount_paise,
                    "currency": "INR",
                    "receipt": str(booking_id),
                    "notes": {"booking_id": str(booking_id)},
                },
            )
            response.raise_for_status()
            provider_order = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise PaymentProviderError("Razorpay order creation failed") from exc

    order_id = provider_order.get("id")
    if (
        not isinstance(order_id, str)
        or not order_id
        or provider_order.get("amount") != amount_paise
        or provider_order.get("currency") != "INR"
    ):
        raise PaymentProviderError("Razorpay returned an invalid order response")
    return order_id


async def create_razorpay_refund(
    *,
    payment_id: str,
    amount_paise: int,
    booking_id: UUID,
) -> RazorpayRefund:
    if not payment_provider_configured():
        raise PaymentProviderError("Razorpay credentials are not configured")
    if amount_paise <= 0:
        raise ValueError("Refund amount must be positive")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            existing_response = await client.get(
                f"{RAZORPAY_PAYMENTS_URL}/{payment_id}/refunds",
                auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                params={"count": 100},
            )
            existing_response.raise_for_status()
            existing_refunds = existing_response.json()
            if not isinstance(existing_refunds, dict) or not isinstance(
                existing_refunds.get("items"), list
            ):
                raise PaymentProviderError("Razorpay returned an invalid refund list")
            active_refunds = [
                refund
                for refund in existing_refunds["items"]
                if isinstance(refund, dict)
                and refund.get("payment_id") == payment_id
                and isinstance(refund.get("id"), str)
                and bool(refund["id"])
                and isinstance(refund.get("status"), str)
                and refund.get("status") in {"pending", "processed"}
                and type(refund.get("amount")) is int
            ]
            refunded_total = sum(refund["amount"] for refund in active_refunds)
            if refunded_total >= amount_paise:
                latest_refund = active_refunds[-1]
                return RazorpayRefund(
                    refund_id=latest_refund["id"],
                    payment_id=payment_id,
                    amount_paise=amount_paise,
                    status=(
                        "pending"
                        if any(
                            refund["status"] == "pending" for refund in active_refunds
                        )
                        else "processed"
                    ),
                )
            response = await client.post(
                f"{RAZORPAY_PAYMENTS_URL}/{payment_id}/refund",
                auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                json={
                    "amount": amount_paise - refunded_total,
                    "notes": {"booking_id": str(booking_id)},
                },
            )
            response.raise_for_status()
            provider_refund = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise PaymentProviderError("Razorpay refund request failed") from exc

    if not isinstance(provider_refund, dict):
        raise PaymentProviderError("Razorpay returned an invalid refund response")
    refund_id = provider_refund.get("id")
    refund_payment_id = provider_refund.get("payment_id")
    refund_amount = provider_refund.get("amount")
    refund_status = provider_refund.get("status")
    if (
        not isinstance(refund_id, str)
        or not refund_id
        or refund_payment_id != payment_id
        or type(refund_amount) is not int
        or refund_amount != amount_paise - refunded_total
        or not isinstance(refund_status, str)
        or refund_status not in {"pending", "processed", "failed"}
    ):
        raise PaymentProviderError("Razorpay returned an invalid refund response")

    return RazorpayRefund(
        refund_id=refund_id,
        payment_id=refund_payment_id,
        amount_paise=refund_amount,
        status=refund_status,
    )
