import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import get_db
from app.core.security import create_access_token
from app.main import app
from app.services.payments import verify_webhook_signature


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def one_or_none(self):
        return self.value

    def mappings(self):
        return self


class FakePaymentSession:
    def __init__(self, *, hold_expired=False):
        self.student_id = uuid4()
        self.booking_id = uuid4()
        self.order_id = None
        self.payment_id = None
        self.status = "pending_payment"
        self.payment_status = "unpaid"
        self.hold_expires_at = datetime.now(UTC) + timedelta(minutes=8)
        if hold_expired:
            self.hold_expires_at = datetime.now(UTC) - timedelta(minutes=1)
            self.status = "expired"
        self.amount_due_paise = 120000
        self.webhook_events = {}
        self.commits = 0

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        params = params or {}
        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(
                {
                    "id": self.student_id,
                    "email": "student@example.com",
                    "full_name": "Test Student",
                    "role": "student",
                    "is_active": True,
                    "timezone": "Asia/Kolkata",
                }
            )
        if "where payment_order_id = :order_id" in query:
            if params.get("order_id") != self.order_id:
                return FakeResult(None)
            return FakeResult(
                {
                    "id": self.booking_id,
                    "amount_due_paise": self.amount_due_paise,
                    "status": self.status,
                    "payment_status": self.payment_status,
                    "payment_id": self.payment_id,
                    "hold_expires_at": self.hold_expires_at,
                }
            )
        if query.startswith("select id, amount_due_paise, status, payment_status"):
            if params.get("booking_id") != self.booking_id:
                return FakeResult(None)
            return FakeResult(
                {
                    "id": self.booking_id,
                    "amount_due_paise": self.amount_due_paise,
                    "status": self.status,
                    "payment_status": self.payment_status,
                    "payment_order_id": self.order_id,
                    "hold_expires_at": self.hold_expires_at,
                    "payment_id": self.payment_id,
                }
            )
        if query.startswith("update bookings"):
            if "payment_order_id = :order_id" in query:
                self.order_id = params["order_id"]
                self.payment_status = "order_created"
            elif "status = 'expired'" in query:
                self.status = "expired"
            elif "status = 'confirmed'" in query:
                self.status = "confirmed"
                self.payment_status = "paid"
                self.payment_id = params["payment_id"]
            elif "payment_status = 'refund_required'" in query:
                self.payment_status = "refund_required"
                self.payment_id = params["payment_id"]
            return FakeResult(None)
        if query.startswith("insert into payment_webhook_events"):
            event_id = params["event_id"]
            if event_id in self.webhook_events:
                return FakeResult(None)
            event_pk = uuid4()
            self.webhook_events[event_id] = {
                "id": event_pk,
                **params,
                "outcome": "received",
            }
            return FakeResult(event_pk)
        if query.startswith("update payment_webhook_events"):
            for event in self.webhook_events.values():
                if event["id"] == params["event_record_id"]:
                    event.update(params)
                    event["outcome"] = params["outcome"]
            return FakeResult(None)
        raise AssertionError(f"Unexpected query: {query}")

    async def scalar(self, statement):
        return datetime.now(UTC)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass


def _client(session):
    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(session.student_id), "student")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_student_creates_and_retries_same_payment_order(monkeypatch):
    import app.api.v1.payments as payments

    session = FakePaymentSession()
    client, headers = _client(session)
    monkeypatch.setattr(payments, "payment_provider_configured", lambda: True)
    created = []

    async def fake_create_order(*, booking_id, amount_paise):
        created.append((booking_id, amount_paise))
        return "order_test_123"

    monkeypatch.setattr(payments, "create_razorpay_order", fake_create_order)
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_public")
    try:
        with client:
            first = client.post(
                f"/api/v1/bookings/{session.booking_id}/payment-order",
                headers=headers,
            )
            retry = client.post(
                f"/api/v1/bookings/{session.booking_id}/payment-order",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert first.status_code == 200
    assert first.json()["order_id"] == "order_test_123"
    assert first.json()["amount_paise"] == 120000
    assert first.json()["key_id"] == "rzp_test_public"
    assert retry.status_code == 200
    assert len(created) == 1


def test_expired_hold_cannot_create_payment_order(monkeypatch):
    import app.api.v1.payments as payments

    session = FakePaymentSession(hold_expired=True)
    client, headers = _client(session)
    monkeypatch.setattr(payments, "payment_provider_configured", lambda: True)
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/payment-order",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert session.status == "expired"


def _signed_webhook_body(event_type, payment):
    return json.dumps(
        {
            "event": event_type,
            "payload": {"payment": {"entity": payment}},
        },
        separators=(",", ":"),
    ).encode()


def _webhook_request(client, session, body, event_id):
    signature = hmac.new(
        settings.RAZORPAY_WEBHOOK_SECRET.encode(),
        body,
        hashlib.sha256,
    ).hexdigest()
    return client.post(
        "/api/v1/webhooks/razorpay",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": signature,
            "X-Razorpay-Event-Id": event_id,
        },
    )


def test_signed_capture_webhook_confirms_booking_and_is_idempotent(monkeypatch):
    import app.api.v1.webhooks as webhooks

    session = FakePaymentSession()
    session.order_id = "order_test_123"
    session.payment_status = "order_created"
    client, _ = _client(session)
    monkeypatch.setattr(webhooks, "webhook_configured", lambda: True)
    monkeypatch.setattr(
        webhooks,
        "verify_webhook_signature",
        lambda payload, signature: signature
        == hmac.new(
            settings.RAZORPAY_WEBHOOK_SECRET.encode(), payload, hashlib.sha256
        ).hexdigest(),
    )
    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", "webhook-test-secret")
    body = _signed_webhook_body(
        "payment.captured",
        {
            "id": "pay_test_123",
            "order_id": session.order_id,
            "amount": session.amount_due_paise,
            "currency": "INR",
            "status": "captured",
        },
    )
    try:
        with client:
            first = _webhook_request(client, session, body, "evt_test_123")
            retry = _webhook_request(client, session, body, "evt_test_123")
    finally:
        app.dependency_overrides.clear()

    assert first.status_code == 200
    assert retry.status_code == 200
    assert session.status == "confirmed"
    assert session.payment_status == "paid"
    assert session.payment_id == "pay_test_123"
    assert len(session.webhook_events) == 1
    assert next(iter(session.webhook_events.values()))["outcome"] == "processed"


def test_expired_hold_capture_is_flagged_for_refund(monkeypatch):
    import app.api.v1.webhooks as webhooks

    session = FakePaymentSession(hold_expired=True)
    session.order_id = "order_test_late"
    client, _ = _client(session)
    monkeypatch.setattr(webhooks, "webhook_configured", lambda: True)
    monkeypatch.setattr(webhooks, "verify_webhook_signature", lambda payload, sig: True)
    body = _signed_webhook_body(
        "payment.captured",
        {
            "id": "pay_test_late",
            "order_id": session.order_id,
            "amount": session.amount_due_paise,
            "currency": "INR",
            "status": "captured",
        },
    )
    try:
        with client:
            response = client.post(
                "/api/v1/webhooks/razorpay",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": "valid",
                    "X-Razorpay-Event-Id": "evt_test_late",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert session.status == "expired"
    assert session.payment_status == "refund_required"
    assert next(iter(session.webhook_events.values()))["outcome"] == "refund_required"


def test_webhook_rejects_invalid_signature(monkeypatch):
    import app.api.v1.webhooks as webhooks

    session = FakePaymentSession()
    client, _ = _client(session)
    monkeypatch.setattr(webhooks, "webhook_configured", lambda: True)
    monkeypatch.setattr(
        webhooks, "verify_webhook_signature", lambda payload, sig: False
    )
    try:
        with client:
            response = client.post(
                "/api/v1/webhooks/razorpay",
                content=b'{"event":"payment.captured"}',
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": "invalid",
                    "X-Razorpay-Event-Id": "evt_invalid",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 400
    assert session.webhook_events == {}


def test_webhook_signature_uses_configured_secret_and_raw_body(monkeypatch):
    secret = "local-webhook-secret"
    body = b'{"event":"payment.captured","payload":{}}'
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", secret)

    assert verify_webhook_signature(body, signature)
    assert not verify_webhook_signature(body + b" ", signature)
