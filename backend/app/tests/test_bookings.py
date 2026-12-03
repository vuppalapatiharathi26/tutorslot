from datetime import UTC, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.core.deps import get_db
from app.core.security import create_access_token
from app.main import app
from app.schemas.availability import WeeklyAvailabilityWindow
from app.services.booking_service import lesson_price_paise


class FakeResult:
    def __init__(self, value):
        self.value = value

    def mappings(self):
        return self

    def one_or_none(self):
        return self.value

    def one(self):
        return self.value

    def all(self):
        return self.value

    def scalar_one_or_none(self):
        return self.value


class FakeBookingSession:
    def __init__(self):
        self.user_id = uuid4()
        self.tutor_id = uuid4()
        self.user = {
            "id": self.user_id,
            "email": "student@example.com",
            "full_name": "Test Student",
            "role": "student",
            "is_active": True,
            "timezone": "Asia/Kolkata",
        }
        self.tutor = {
            "id": self.tutor_id,
            "status": "active",
            "is_published": True,
            "hourly_rate_paise": 120001,
            "timezone": "Asia/Kolkata",
        }
        self.weekday = (
            datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=3)
        ).weekday()
        self.booking = None
        self.commit_count = 0
        self.insert_count = 0

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        params = params or {}
        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(self.user)
        if query.startswith("select t.id, t.status, t.is_published"):
            return FakeResult(self.tutor)
        if query.startswith("select id, tutor_id, student_id, starts_at"):
            if (
                self.booking is not None
                and self.booking["student_id"] == params["student_id"]
                and self.booking["idempotency_key"] == params["idempotency_key"]
            ):
                return FakeResult(self.booking)
            return FakeResult(None)
        if query.startswith("update bookings"):
            return FakeResult(None)
        if query.startswith("select weekday, start_time, end_time"):
            return FakeResult(
                [
                    WeeklyAvailabilityWindow(
                        weekday=self.weekday,
                        start_time=time(0),
                        end_time=time(23, 59),
                    )
                ]
            )
        if query.startswith("select local_date, is_closed, start_time, end_time"):
            return FakeResult([])
        if query.startswith("insert into bookings"):
            self.insert_count += 1
            if self.booking is not None:
                return FakeResult(None)
            self.booking = {
                **params,
                "id": uuid4(),
                "status": "pending_payment",
                "created_at": datetime.now(UTC),
                "idempotency_key": params["idempotency_key"],
            }
            return FakeResult(self.booking)
        raise AssertionError(f"Unexpected query: {query}")

    async def commit(self):
        self.commit_count += 1

    async def rollback(self):
        pass


def _client(session):
    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(session.user_id), "student")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_student_creates_a_idempotent_booking_hold():
    session = FakeBookingSession()
    client, headers = _client(session)
    starts_at = datetime.now(ZoneInfo("Asia/Kolkata")).replace(
        hour=10, minute=0, second=0, microsecond=0
    ) + timedelta(days=3)
    try:
        with client:
            response = client.post(
                "/api/v1/bookings/holds",
                headers={**headers, "Idempotency-Key": "hold-request-0001"},
                json={
                    "tutor_id": str(session.tutor_id),
                    "starts_at": starts_at.isoformat(),
                    "duration_minutes": 30,
                },
            )
            retry = client.post(
                "/api/v1/bookings/holds",
                headers={**headers, "Idempotency-Key": "hold-request-0001"},
                json={
                    "tutor_id": str(session.tutor_id),
                    "starts_at": starts_at.isoformat(),
                    "duration_minutes": 30,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    assert response.json()["status"] == "pending_payment"
    assert response.json()["amount_due_paise"] == 60001
    assert retry.status_code == 201
    assert retry.json()["id"] == response.json()["id"]
    assert session.insert_count == 1
    assert session.commit_count == 1


def test_reusing_idempotency_key_for_different_booking_is_rejected():
    session = FakeBookingSession()
    client, headers = _client(session)
    starts_at = datetime.now(ZoneInfo("Asia/Kolkata")).replace(
        hour=10, minute=0, second=0, microsecond=0
    ) + timedelta(days=3)
    body = {
        "tutor_id": str(session.tutor_id),
        "starts_at": starts_at.isoformat(),
        "duration_minutes": 30,
    }
    try:
        with client:
            first = client.post(
                "/api/v1/bookings/holds",
                headers={**headers, "Idempotency-Key": "hold-request-0002"},
                json=body,
            )
            body["duration_minutes"] = 60
            second = client.post(
                "/api/v1/bookings/holds",
                headers={**headers, "Idempotency-Key": "hold-request-0002"},
                json=body,
            )
    finally:
        app.dependency_overrides.clear()

    assert first.status_code == 201
    assert second.status_code == 409


def test_lesson_price_rounds_to_whole_paise():
    assert lesson_price_paise(120001, 30) == 60001
