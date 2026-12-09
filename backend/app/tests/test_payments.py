import asyncio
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
from app.services.payments import (
    RazorpayPayment,
    verify_checkout_signature,
    verify_webhook_signature,
)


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
        self.cancellation_code = None
        self.refund_id = None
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
                    "cancellation_code": self.cancellation_code,
                }
            )
        if query.startswith("select id, status, payment_status, amount_due_paise"):
            if params.get("payment_id") != self.payment_id:
                return FakeResult(None)
            return FakeResult(
                {
                    "id": self.booking_id,
                    "status": self.status,
                    "payment_status": self.payment_status,
                    "amount_due_paise": self.amount_due_paise,
                    "cancellation_code": self.cancellation_code,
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
                    "cancellation_code": self.cancellation_code,
                }
            )
        if query.startswith("update bookings"):
            if "payment_order_id = :order_id" in query:
                self.order_id = params["order_id"]
                self.payment_status = "order_created"
            if "status = 'expired'" in query or "then 'expired'" in query:
                self.status = "expired"
            if "status = 'confirmed'" in query:
                self.status = "confirmed"
                self.payment_status = "paid"
                self.payment_id = params["payment_id"]
            if "payment_status = 'refund_required'" in query:
                self.payment_status = "refund_required"
                self.payment_id = params["payment_id"]
            if "payment_status = 'refund_pending'" in query:
                self.payment_status = "refund_pending"
                if "payment_id = :payment_id" in query:
                    self.payment_id = params["payment_id"]
            if "payment_status = :payment_status" in query:
                self.payment_status = params["payment_status"]
                self.refund_id = params.get("refund_id")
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


def test_checkout_signature_uses_razorpay_key_secret(monkeypatch):
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_id")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", "checkout-secret")
    message = b"order_test_123|pay_test_123"
    signature = hmac.new(
        b"checkout-secret",
        message,
        hashlib.sha256,
    ).hexdigest()

    assert verify_checkout_signature(
        order_id="order_test_123",
        payment_id="pay_test_123",
        signature=signature,
    )
    assert not verify_checkout_signature(
        order_id="order_test_123",
        payment_id="pay_test_123",
        signature="invalid",
    )


def test_razorpay_full_refund_uses_booking_reference(monkeypatch):
    import app.services.payments as payments_service

    booking_id = uuid4()
    request_data = {}

    class FakeResponse:
        def __init__(self, value):
            self.value = value

        def raise_for_status(self):
            return None

        def json(self):
            return self.value

    class FakeClient:
        def __init__(self, *, timeout):
            assert timeout == 10.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, *, auth, params):
            request_data["refund_list_url"] = url
            return FakeResponse({"items": []})

        async def post(self, url, *, auth, json):
            request_data.update(url=url, auth=auth, body=json)
            return FakeResponse(
                {
                    "id": "rfnd_test_123",
                    "payment_id": "pay_test_123",
                    "amount": 120000,
                    "status": "pending",
                }
            )

    monkeypatch.setattr(payments_service.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_id")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", "test-secret")

    refund = asyncio.run(
        payments_service.create_razorpay_refund(
            payment_id="pay_test_123",
            amount_paise=120000,
            booking_id=booking_id,
        )
    )

    assert refund.refund_id == "rfnd_test_123"
    assert refund.status == "pending"
    assert request_data["url"].endswith("/pay_test_123/refund")
    assert request_data["refund_list_url"].endswith("/pay_test_123/refunds")
    assert request_data["body"] == {
        "amount": 120000,
        "notes": {"booking_id": str(booking_id)},
    }


def test_razorpay_refund_retry_reuses_existing_full_refund(monkeypatch):
    import app.services.payments as payments_service

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "items": [
                    {
                        "id": "rfnd_test_existing",
                        "payment_id": "pay_test_123",
                        "amount": 120000,
                        "status": "processed",
                    }
                ]
            }

    class FakeClient:
        def __init__(self, *, timeout):
            assert timeout == 10.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, *_args, **_kwargs):
            return FakeResponse()

        async def post(self, *_args, **_kwargs):
            raise AssertionError("A full refund already exists")

    monkeypatch.setattr(payments_service.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_id")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", "test-secret")

    refund = asyncio.run(
        payments_service.create_razorpay_refund(
            payment_id="pay_test_123",
            amount_paise=120000,
            booking_id=uuid4(),
        )
    )

    assert refund.refund_id == "rfnd_test_existing"
    assert refund.status == "processed"


def test_checkout_verification_confirms_captured_payment(monkeypatch):
    import app.api.v1.payments as payments

    session = FakePaymentSession()
    session.order_id = "order_test_123"
    session.payment_status = "order_created"
    client, headers = _client(session)
    monkeypatch.setattr(payments, "payment_provider_configured", lambda: True)
    monkeypatch.setattr(payments, "verify_checkout_signature", lambda **kwargs: True)

    async def fake_fetch_payment(payment_id):
        return RazorpayPayment(
            payment_id=payment_id,
            order_id=session.order_id,
            amount_paise=session.amount_due_paise,
            currency="INR",
            status="captured",
        )

    monkeypatch.setattr(payments, "fetch_razorpay_payment", fake_fetch_payment)
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/verify-payment",
                headers=headers,
                json={
                    "razorpay_order_id": session.order_id,
                    "razorpay_payment_id": "pay_test_123",
                    "razorpay_signature": "verified-signature",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["outcome"] == "confirmed"
    assert response.json()["booking_status"] == "confirmed"
    assert session.status == "confirmed"
    assert session.payment_status == "paid"
    assert session.payment_id == "pay_test_123"


def test_checkout_verification_keeps_authorized_payment_pending(monkeypatch):
    import app.api.v1.payments as payments

    session = FakePaymentSession()
    session.order_id = "order_test_123"
    session.payment_status = "order_created"
    client, headers = _client(session)
    monkeypatch.setattr(payments, "payment_provider_configured", lambda: True)
    monkeypatch.setattr(payments, "verify_checkout_signature", lambda **kwargs: True)

    async def fake_fetch_payment(payment_id):
        return RazorpayPayment(
            payment_id=payment_id,
            order_id=session.order_id,
            amount_paise=session.amount_due_paise,
            currency="INR",
            status="authorized",
        )

    monkeypatch.setattr(payments, "fetch_razorpay_payment", fake_fetch_payment)
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/verify-payment",
                headers=headers,
                json={
                    "razorpay_order_id": session.order_id,
                    "razorpay_payment_id": "pay_test_123",
                    "razorpay_signature": "verified-signature",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["outcome"] == "pending"
    assert response.json()["booking_status"] == "pending_payment"
    assert session.status == "pending_payment"


def test_checkout_capture_after_expiry_is_flagged_for_refund(monkeypatch):
    import app.api.v1.payments as payments

    session = FakePaymentSession(hold_expired=True)
    session.order_id = "order_test_expired"
    client, headers = _client(session)
    monkeypatch.setattr(payments, "payment_provider_configured", lambda: True)
    monkeypatch.setattr(payments, "verify_checkout_signature", lambda **kwargs: True)

    async def fake_fetch_payment(payment_id):
        return RazorpayPayment(
            payment_id=payment_id,
            order_id=session.order_id,
            amount_paise=session.amount_due_paise,
            currency="INR",
            status="captured",
        )

    monkeypatch.setattr(payments, "fetch_razorpay_payment", fake_fetch_payment)
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/verify-payment",
                headers=headers,
                json={
                    "razorpay_order_id": session.order_id,
                    "razorpay_payment_id": "pay_test_late",
                    "razorpay_signature": "verified-signature",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["outcome"] == "refund_review"
    assert response.json()["booking_status"] == "expired"
    assert session.status == "expired"
    assert session.payment_status == "refund_required"
    assert session.payment_id == "pay_test_late"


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


def _signed_refund_webhook_body(event_type, refund):
    return json.dumps(
        {
            "event": event_type,
            "payload": {"refund": {"entity": refund}},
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


def test_capture_after_student_cancellation_automatically_requests_refund(monkeypatch):
    import app.api.v1.webhooks as webhooks

    session = FakePaymentSession()
    session.order_id = "order_test_cancelled"
    session.status = "cancelled"
    session.cancellation_code = "student_cancelled"
    session.payment_status = "order_created"
    client, _ = _client(session)
    refund_requests = []

    async def fake_request_refund(
        _db_session, *, booking_id, payment_id, amount_paise
    ):
        refund_requests.append((booking_id, payment_id, amount_paise))
        return "refund_pending"

    monkeypatch.setattr(webhooks, "webhook_configured", lambda: True)
    monkeypatch.setattr(webhooks, "verify_webhook_signature", lambda *_args: True)
    monkeypatch.setattr(webhooks, "request_booking_refund", fake_request_refund)
    body = _signed_webhook_body(
        "payment.captured",
        {
            "id": "pay_test_cancelled",
            "order_id": session.order_id,
            "amount": session.amount_due_paise,
            "currency": "INR",
            "status": "captured",
        },
    )
    try:
        with client:
            response = _webhook_request(
                client,
                session,
                body,
                "evt_test_student_cancelled",
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert session.status == "cancelled"
    assert session.payment_status == "refund_pending"
    assert session.payment_id == "pay_test_cancelled"
    assert refund_requests == [
        (session.booking_id, "pay_test_cancelled", session.amount_due_paise),
    ]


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


def test_capture_after_pending_hold_deadline_is_flagged_for_refund(monkeypatch):
    import app.api.v1.webhooks as webhooks

    session = FakePaymentSession()
    session.order_id = "order_test_late"
    session.hold_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    client, _ = _client(session)
    monkeypatch.setattr(webhooks, "webhook_configured", lambda: True)
    monkeypatch.setattr(webhooks, "verify_webhook_signature", lambda payload, sig: True)
    body = _signed_webhook_body(
        "payment.captured",
        {
            "id": "pay_test_late_pending",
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
                    "X-Razorpay-Event-Id": "evt_test_late_pending",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert session.status == "expired"
    assert session.payment_status == "refund_required"
    assert session.payment_id == "pay_test_late_pending"
    assert next(iter(session.webhook_events.values()))["outcome"] == "refund_required"


def test_processed_suspension_refund_webhook_updates_booking(monkeypatch):
    import app.api.v1.webhooks as webhooks

    session = FakePaymentSession()
    session.status = "cancelled"
    session.cancellation_code = "tutor_suspended"
    session.payment_status = "refund_pending"
    session.payment_id = "pay_test_suspended"
    client, _ = _client(session)
    monkeypatch.setattr(webhooks, "webhook_configured", lambda: True)
    monkeypatch.setattr(webhooks, "verify_webhook_signature", lambda payload, sig: True)

    async def fake_request_refund(db_session, *, booking_id, payment_id, amount_paise):
        assert booking_id == session.booking_id
        assert payment_id == session.payment_id
        assert amount_paise == session.amount_due_paise
        db_session.payment_status = "refunded"
        return "refunded"

    monkeypatch.setattr(webhooks, "request_booking_refund", fake_request_refund)
    body = _signed_refund_webhook_body(
        "refund.processed",
        {
            "id": "rfnd_test_suspended",
            "payment_id": session.payment_id,
            "amount": session.amount_due_paise,
            "status": "processed",
        },
    )
    try:
        with client:
            response = _webhook_request(
                client,
                session,
                body,
                "event_refund_processed_01",
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert session.payment_status == "refunded"
    assert session.refund_id == "rfnd_test_suspended"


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
