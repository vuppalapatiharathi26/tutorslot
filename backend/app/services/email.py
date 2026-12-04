import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings


class EmailDeliveryError(Exception):
    pass


def _send_email(recipient: str, subject: str, body: str) -> None:
    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)

    try:
        if settings.SMTP_USE_SSL:
            server = smtplib.SMTP_SSL(
                settings.SMTP_HOST,
                settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
                context=ssl.create_default_context(),
            )
        else:
            server = smtplib.SMTP(
                settings.SMTP_HOST,
                settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
            )
        with server:
            if settings.SMTP_STARTTLS and not settings.SMTP_USE_SSL:
                server.starttls(context=ssl.create_default_context())
            if settings.SMTP_USERNAME:
                server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            server.send_message(message)
    except (OSError, smtplib.SMTPException, ssl.SSLError) as exc:
        raise EmailDeliveryError("Could not deliver the notification email") from exc


async def send_email(*, recipient: str, subject: str, body: str) -> None:
    await asyncio.to_thread(_send_email, recipient, subject, body)


async def deliver_tutor_outbox(
    session: AsyncSession,
    tutor_id: UUID,
) -> dict[str, int]:
    totals = {"attempted": 0, "sent": 0, "failed": 0}
    while True:
        result = await session.execute(
            text("""
                SELECT id, recipient_email, subject, body
                FROM email_outbox
                WHERE tutor_id = :tutor_id
                  AND status = 'pending'
                ORDER BY created_at, id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """),
            {"tutor_id": tutor_id},
        )
        notification = result.mappings().one_or_none()
        if notification is None:
            break
        totals["attempted"] += 1
        try:
            await send_email(
                recipient=notification["recipient_email"],
                subject=notification["subject"],
                body=notification["body"],
            )
        except EmailDeliveryError as exc:
            await session.execute(
                text("""
                    UPDATE email_outbox
                    SET status = 'failed',
                        attempts = attempts + 1,
                        last_error = :error
                    WHERE id = :notification_id
                    """),
                {
                    "error": str(exc),
                    "notification_id": notification["id"],
                },
            )
            totals["failed"] += 1
        else:
            await session.execute(
                text("""
                    UPDATE email_outbox
                    SET status = 'sent',
                        attempts = attempts + 1,
                        last_error = NULL,
                        sent_at = now()
                    WHERE id = :notification_id
                    """),
                {"notification_id": notification["id"]},
            )
            totals["sent"] += 1
        await session.commit()
    return totals
