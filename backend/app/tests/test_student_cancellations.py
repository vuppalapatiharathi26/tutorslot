from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from app.api.v1 import bookings
from app.core.deps import get_db
from app.core.security import create_access_token
from app.main import app


class FakeResult:
    def __init__(self, value):
        self.value = value

    def mappings(self):
        return self

    def one_or_none(self):
        return self.value

    def all(self):
        return self.value

    def scalar_one(self):
        return self.value


class FakeCancellationSession:
    def __init__(self, *, status="confirmed", starts_in=timedelta(days=3)):
        self.user_id = uuid4()
        self.tutor_id = uuid4()
        self.booking_id = uuid4()
        self.user = {
            "id": self.user_id,
            "email": "student@example.com",
            "full_name": "Test Student",
            "role": "student",
            "is_active": True,
            "timezone": "Asia/Kolkata",
        }
        self.booking = {
            "id": self.booking_id,
            "tutor_id": self.tutor_id,
            "starts_at": datetime.now(UTC) + starts_in,
            "ends_at": datetime.now(UTC) + starts_in + timedelta(hours=1),
            "status": status,
            "payment_status": "paid" if status == "confirmed" else "order_created",
            "payment_id": "pay_test_123" if status == "confirmed" else None,
            "amount_due_paise": 120000,
            "hold_expires_at": datetime.now(UTC) + timedelta(minutes=8),
            "student_name": "Test Student",
            "student_email": "student@example.com",
            "tutor_name": "Test Tutor",
            "tutor_email": "tutor@example.com",
        }
        self.notifications = []
        self.commits = 0

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        params = params or {}
        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(self.user)
        if query.startswith("select b.id, b.tutor_id, b.starts_at"):
            return FakeResult(self.booking)
        if query.startswith("update bookings"):
            if "cancellation_code = 'student_cancelled'" in query:
                self.booking["status"] = "cancelled"
            elif "payment_status = 'refund_required'" in query:
                self.booking["payment_status"] = "refund_required"
            elif "payment_status = :payment_status" in query:
                self.booking["payment_status"] = params["payment_status"]
            return FakeResult(None)
        if query.startswith("insert into email_outbox"):
            self.notifications.append(params)
            return FakeResult(None)
        raise AssertionError(f"Unexpected query: {query}")

    async def commit(self):
        self.commits += 1


class FakeHistorySession:
    def __init__(self):
        self.user_id = uuid4()
        self.user = {
            "id": self.user_id,
            "email": "student@example.com",
            "full_name": "Test Student",
            "role": "student",
            "is_active": True,
            "timezone": "Asia/Kolkata",
        }
        self.rows = [
            {
                "id": uuid4(),
                "tutor_id": uuid4(),
                "student_id": self.user_id,
                "starts_at": datetime.now(UTC) - timedelta(days=30 + index),
                "ends_at": datetime.now(UTC)
                - timedelta(days=30 + index)
                + timedelta(hours=1),
                "duration_minutes": 60,
                "hourly_rate_paise": 120000,
                "amount_due_paise": 120000,
                "status": "confirmed",
                "attendance_status": "not_recorded",
                "payment_status": "paid",
                "cancellation_reason": None,
                "hold_expires_at": None,
                "created_at": datetime.now(UTC) - timedelta(days=30 + index),
            }
            for index in range(23)
        ]

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        params = params or {}
        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(self.user)
        if query.startswith("update bookings"):
            return FakeResult(None)
        if query.startswith("select count(*) from bookings"):
            return FakeResult(len(self.rows))
        if query.startswith("select id, tutor_id, student_id, starts_at"):
            start = params["offset"]
            end = start + params["limit"]
            return FakeResult(self.rows[start:end])
        raise AssertionError(f"Unexpected query: {query}")

    async def commit(self):
        return None


def _client(session):
    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(session.user_id), "student")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_student_booking_history_returns_requested_page_and_total():
    session = FakeHistorySession()
    client, headers = _client(session)
    try:
        with client:
            response = client.get(
                "/api/v1/bookings/me?limit=3&offset=20",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["total"] == 23
    assert len(response.json()["bookings"]) == 3


def test_student_cancels_paid_lesson_and_receives_refund_and_email_updates(
    monkeypatch,
):
    session = FakeCancellationSession()
    client, headers = _client(session)
    refund_requests = []

    async def fake_request_refund(_session, *, booking_id, payment_id, amount_paise):
        refund_requests.append((booking_id, payment_id, amount_paise))
        session.booking["payment_status"] = "refund_pending"
        return "refund_pending"

    async def fake_deliver_tutor_outbox(_session, tutor_id):
        assert tutor_id == session.tutor_id
        return {"attempted": 2, "sent": 2, "failed": 0}

    monkeypatch.setattr(bookings, "request_booking_refund", fake_request_refund)
    monkeypatch.setattr(bookings, "deliver_tutor_outbox", fake_deliver_tutor_outbox)
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/cancel",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "booking_id": str(session.booking_id),
        "booking_status": "cancelled",
        "payment_status": "refund_pending",
        "emails_sent": 2,
        "emails_failed": 0,
    }
    assert session.booking["status"] == "cancelled"
    assert {item["recipient_email"] for item in session.notifications} == {
        "student@example.com",
        "tutor@example.com",
    }
    assert refund_requests == [
        (session.booking_id, "pay_test_123", 120000),
    ]


def test_student_cannot_cancel_confirmed_lesson_inside_24_hour_cutoff(
    monkeypatch,
):
    session = FakeCancellationSession(
        starts_in=timedelta(hours=23),
    )
    client, headers = _client(session)
    monkeypatch.setattr(
        bookings,
        "request_booking_refund",
        lambda *_args, **_kwargs: None,
    )
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/cancel",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert session.booking["status"] == "confirmed"
    assert session.notifications == []


def test_student_can_release_active_unpaid_booking_hold(monkeypatch):
    session = FakeCancellationSession(
        status="pending_payment",
        starts_in=timedelta(days=1),
    )
    client, headers = _client(session)

    async def unexpected_delivery(*_args, **_kwargs):
        raise AssertionError("Unpaid holds should not send cancellation emails")

    monkeypatch.setattr(bookings, "deliver_tutor_outbox", unexpected_delivery)
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/cancel",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["booking_status"] == "cancelled"
    assert response.json()["payment_status"] == "order_created"
    assert response.json()["emails_sent"] == 0
    assert session.booking["status"] == "cancelled"
    assert session.notifications == []
