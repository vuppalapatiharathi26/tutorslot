import asyncio

from app.core.config import settings
from app.services import email as email_service


def test_smtp_email_uses_configured_sender_and_recipient(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            assert host == "mail.example.test"
            assert port == 587
            assert timeout == 10

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def starttls(self, *, context):
            return None

        def login(self, username, password):
            assert username == "smtp-user"
            assert password == "smtp-password"

        def send_message(self, message):
            sent.append(message)

    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(settings, "SMTP_HOST", "mail.example.test")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_FROM", "no-reply@example.test")
    monkeypatch.setattr(settings, "SMTP_USERNAME", "smtp-user")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "smtp-password")
    monkeypatch.setattr(settings, "SMTP_STARTTLS", True)
    monkeypatch.setattr(settings, "SMTP_USE_SSL", False)

    asyncio.run(
        email_service.send_email(
            recipient="student@example.test",
            subject="Class cancelled",
            body="The lesson was cancelled.",
        )
    )

    assert len(sent) == 1
    assert sent[0]["From"] == "no-reply@example.test"
    assert sent[0]["To"] == "student@example.test"
    assert sent[0]["Subject"] == "Class cancelled"
    assert sent[0].get_content().strip() == "The lesson was cancelled."
