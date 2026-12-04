from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.payments import (
    PaymentProviderError,
    create_razorpay_refund,
)


async def request_booking_refund(
    session: AsyncSession,
    *,
    booking_id: UUID,
    payment_id: str,
    amount_paise: int,
) -> str:
    try:
        refund = await create_razorpay_refund(
            payment_id=payment_id,
            amount_paise=amount_paise,
            booking_id=booking_id,
        )
    except PaymentProviderError:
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
        return "refund_required"

    payment_status = {
        "pending": "refund_pending",
        "processed": "refunded",
        "failed": "refund_required",
    }[refund.status]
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
            "refund_id": refund.refund_id,
            "booking_id": booking_id,
        },
    )
    await session.commit()
    return payment_status
