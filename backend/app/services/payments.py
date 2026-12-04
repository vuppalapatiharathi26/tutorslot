import hashlib
import hmac
from uuid import UUID

import httpx

from app.core.config import settings

RAZORPAY_ORDERS_URL = "https://api.razorpay.com/v1/orders"


class PaymentProviderError(Exception):
    pass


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
