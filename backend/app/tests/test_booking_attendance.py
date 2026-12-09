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


class FakeAttendanceSession:
    def __init__(self, *, ends_at, attendance_status="not_recorded"):
        self.user_id = uuid4()
        self.tutor_id = uuid4()
        self.booking_id = uuid4()
        self.user = {
            "id": self.user_id,
            "email": "tutor@example.com",
            "full_name": "Test Tutor",
            "role": "tutor",
            "is_active": True,
            "timezone": "Asia/Kolkata",
        }
        self.booking = {
            "id": self.booking_id,
            "tutor_id": self.tutor_id,
            "student_id": uuid4(),
            "starts_at": ends_at - timedelta(minutes=60),
            "ends_at": ends_at,
            "status": "confirmed",
            "attendance_status": attendance_status,
            "student_name": "Test Student",
            "student_email": "student@example.com",
            "tutor_name": "Test Tutor",
            "tutor_email": "tutor@example.com",
        }
        self.notifications = []
        self.attendance_updated = False

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(self.user)
        if query.startswith("select b.id, b.tutor_id, b.student_id"):
            return FakeResult(self.booking)
        if query.startswith("update bookings"):
            self.attendance_updated = True
            return FakeResult(None)
        if query.startswith("insert into email_outbox"):
            self.notifications.append(params)
            return FakeResult(None)
        raise AssertionError(f"Unexpected query: {query}")

    async def commit(self):
        return None


def _client(session):
    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(session.user_id), "tutor")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_tutor_marks_completed_lesson_missed_and_emails_both_parties(monkeypatch):
    session = FakeAttendanceSession(ends_at=datetime.now(UTC) - timedelta(minutes=1))
    client, headers = _client(session)
    delivered = []

    async def fake_deliver_tutor_outbox(_session, tutor_id):
        delivered.append(tutor_id)
        return {"attempted": 2, "sent": 2, "failed": 0}

    monkeypatch.setattr(bookings, "deliver_tutor_outbox", fake_deliver_tutor_outbox)
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/student-missed",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "booking_id": str(session.booking_id),
        "attendance_status": "student_missed",
        "emails_sent": 2,
        "emails_failed": 0,
    }
    assert session.attendance_updated
    assert len(session.notifications) == 2
    assert {item["recipient_email"] for item in session.notifications} == {
        "student@example.com",
        "tutor@example.com",
    }
    assert delivered == [session.tutor_id]


def test_tutor_cannot_mark_lesson_missed_before_it_ends(monkeypatch):
    session = FakeAttendanceSession(ends_at=datetime.now(UTC) + timedelta(hours=1))
    client, headers = _client(session)
    monkeypatch.setattr(
        bookings,
        "deliver_tutor_outbox",
        lambda *_args: None,
    )
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/student-missed",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert session.attendance_updated is False
    assert session.notifications == []


def test_tutor_cannot_record_no_show_twice(monkeypatch):
    session = FakeAttendanceSession(
        ends_at=datetime.now(UTC) - timedelta(minutes=1),
        attendance_status="student_missed",
    )
    client, headers = _client(session)
    monkeypatch.setattr(
        bookings,
        "deliver_tutor_outbox",
        lambda *_args: None,
    )
    try:
        with client:
            response = client.post(
                f"/api/v1/bookings/{session.booking_id}/student-missed",
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert session.attendance_updated is False
    assert session.notifications == []
