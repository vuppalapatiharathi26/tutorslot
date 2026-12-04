from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.deps import get_db
from app.core.security import create_access_token
from app.main import app


class FakeResult:
    def __init__(self, value=None, *, scalar=None):
        self.value = value
        self.scalar = scalar

    def mappings(self):
        return self

    def all(self):
        return self.value

    def one_or_none(self):
        return self.value

    def scalar_one(self):
        return self.scalar


class FakeOwnerSession:
    def __init__(self):
        self.owner_id = uuid4()
        self.tutor_id = uuid4()
        self.booking_id = uuid4()
        self.owner = {
            "id": self.owner_id,
            "email": "owner@example.com",
            "full_name": "Test Owner",
            "role": "org_owner",
            "is_active": True,
            "timezone": "Asia/Kolkata",
        }
        self.tutor = {
            "id": self.tutor_id,
            "status": "active",
            "is_published": True,
            "status_reason": None,
            "full_name": "Test Tutor",
            "email": "tutor@example.com",
        }
        self.booking = {
            "id": self.booking_id,
            "starts_at": datetime.now(UTC) + timedelta(days=2),
            "amount_due_paise": 120000,
            "payment_status": "paid",
            "payment_id": "pay_test_123",
            "student_name": "Test Student",
            "student_email": "student@example.com",
        }
        self.emails = []
        self.commits = 0

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(self.owner)
        if query.startswith("select t.id, t.status, t.is_published, t.status_reason"):
            return FakeResult(self.tutor)
        if query.startswith("select b.id, b.starts_at, b.amount_due_paise"):
            return FakeResult([self.booking])
        if query.startswith("update tutors set status = 'suspended'"):
            self.tutor["status"] = "suspended"
            self.tutor["is_published"] = False
            return FakeResult()
        if query.startswith("update bookings set status = 'cancelled'"):
            return FakeResult([])
        if query.startswith("insert into email_outbox"):
            self.emails.append(params)
            return FakeResult()
        if query.startswith("select count(*) from bookings"):
            return FakeResult(scalar=0)
        raise AssertionError(f"Unexpected query: {query}")

    async def commit(self):
        self.commits += 1


def test_owner_suspension_cancels_future_lesson_and_requests_refund(monkeypatch):
    import app.api.v1.owner as owner_api

    session = FakeOwnerSession()

    async def override_get_db():
        yield session

    async def fake_refund(*args, **kwargs):
        return "refund_pending"

    async def fake_deliver_outbox(*args, **kwargs):
        return {"attempted": 2, "sent": 2, "failed": 0}

    monkeypatch.setattr(owner_api, "request_booking_refund", fake_refund)
    monkeypatch.setattr(owner_api, "deliver_tutor_outbox", fake_deliver_outbox)
    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(session.owner_id), "org_owner")
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/owner/tutors/{session.tutor_id}/suspend",
                headers={"Authorization": f"Bearer {token}"},
                json={"reason": "Repeated policy violations"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["tutor_status"] == "suspended"
    assert payload["is_published"] is False
    assert payload["cancelled_lessons"] == 1
    assert payload["refunds_requested"] == 1
    assert payload["emails_sent"] == 2
    assert len(session.emails) == 2
    assert session.tutor["status"] == "suspended"
