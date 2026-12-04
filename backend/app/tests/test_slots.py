from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.deps import get_db
from app.core.security import create_access_token
from app.main import app
from app.schemas.availability import (
    DateOverrideResponse,
    TimeWindow,
    WeeklyAvailabilityUpdateRequest,
    WeeklyAvailabilityWindow,
)
from app.services.slots import generate_candidate_slots


class FakeResult:
    def __init__(self, value):
        self.value = value

    def mappings(self):
        return self

    def all(self):
        return self.value

    def one_or_none(self):
        return self.value

    def scalar_one_or_none(self):
        return self.value


class FakeSession:
    def __init__(self, tutor_status="active"):
        self.user_id = uuid4()
        self.tutor_id = uuid4()
        self.tutor_status = tutor_status
        self.user = {
            "id": self.user_id,
            "email": "tutor@example.com",
            "full_name": "Test Tutor",
            "role": "tutor",
            "is_active": True,
            "timezone": "Asia/Kolkata",
        }
        self.windows = []
        self.commit_count = 0

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        params = params or {}
        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(self.user)
        if query.startswith("select id, status from tutors"):
            return FakeResult({"id": self.tutor_id, "status": self.tutor_status})
        if query.startswith("delete from tutor_weekly_availability"):
            self.windows.clear()
            return FakeResult(None)
        if query.startswith("insert into tutor_weekly_availability"):
            self.windows.extend(params)
            return FakeResult(None)
        if query.startswith("select weekday, start_time, end_time"):
            return FakeResult(self.windows)
        if query.startswith("select local_date, is_closed, start_time, end_time"):
            return FakeResult([])
        if query.startswith("select id, starts_at, ends_at from bookings"):
            return FakeResult([])
        raise AssertionError(f"Unexpected query: {query}")

    async def commit(self):
        self.commit_count += 1


def test_tutor_can_replace_weekly_availability():
    fake_session = FakeSession()

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(fake_session.user_id), "tutor")
    try:
        with TestClient(app) as client:
            response = client.put(
                "/api/v1/tutors/me/availability",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "windows": [
                        {
                            "weekday": 0,
                            "start_time": "09:00",
                            "end_time": "12:00",
                        },
                        {
                            "weekday": 2,
                            "start_time": "14:00",
                            "end_time": "17:00",
                        },
                    ]
                },
            )
            listed = client.get(
                "/api/v1/tutors/me/availability",
                headers={"Authorization": f"Bearer {token}"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["timezone"] == "Asia/Kolkata"
    assert listed.status_code == 200
    assert len(listed.json()["windows"]) == 2
    assert fake_session.commit_count == 1


def test_suspended_tutor_cannot_change_availability():
    fake_session = FakeSession(tutor_status="suspended")

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(fake_session.user_id), "tutor")
    try:
        with TestClient(app) as client:
            response = client.put(
                "/api/v1/tutors/me/availability",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "windows": [
                        {
                            "weekday": 0,
                            "start_time": "09:00",
                            "end_time": "12:00",
                        }
                    ]
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert fake_session.commit_count == 0


def test_timezone_aware_time_returns_validation_error_instead_of_server_error():
    fake_session = FakeSession()

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(fake_session.user_id), "tutor")
    try:
        with TestClient(app) as client:
            response = client.put(
                "/api/v1/tutors/me/availability",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "windows": [
                        {
                            "weekday": 1,
                            "start_time": "07:00:00.405Z",
                            "end_time": "08:00:00.405Z",
                        }
                    ]
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    error = response.json()["error"]["details"]["errors"][0]
    assert error["loc"] == ["body", "windows", 0, "start_time"]
    assert "without a timezone" in error["msg"]


def test_weekly_availability_rejects_overlapping_windows():
    with pytest.raises(ValueError, match="must not overlap"):
        WeeklyAvailabilityUpdateRequest(
            windows=[
                {
                    "weekday": 1,
                    "start_time": "09:00",
                    "end_time": "11:00",
                },
                {
                    "weekday": 1,
                    "start_time": "10:30",
                    "end_time": "12:00",
                },
            ]
        )


def test_slot_generation_uses_local_availability_and_minimum_notice():
    windows = [
        WeeklyAvailabilityWindow(
            weekday=0,
            start_time=time(9),
            end_time=time(12),
        )
    ]
    slots = generate_candidate_slots(
        weekly_windows=windows,
        date_overrides=[],
        start_date=date(2030, 1, 7),
        end_date=date(2030, 1, 7),
        duration_minutes=60,
        timezone_name="Asia/Kolkata",
        now=datetime(2030, 1, 6, 12, tzinfo=UTC),
        min_notice_hours=2,
        horizon_days=30,
    )

    assert [(slot.starts_at.hour, slot.starts_at.minute) for slot in slots] == [
        (3, 30),
        (4, 0),
        (4, 30),
        (5, 0),
        (5, 30),
    ]
    assert all(slot.ends_at - slot.starts_at == timedelta(hours=1) for slot in slots)


def test_closed_date_override_replaces_weekly_availability():
    windows = [
        WeeklyAvailabilityWindow(
            weekday=0,
            start_time=time(9),
            end_time=time(12),
        )
    ]
    overrides = [
        DateOverrideResponse(
            local_date=date(2030, 1, 7),
            is_closed=True,
            windows=[],
            timezone="Asia/Kolkata",
        )
    ]

    slots = generate_candidate_slots(
        weekly_windows=windows,
        date_overrides=overrides,
        start_date=date(2030, 1, 7),
        end_date=date(2030, 1, 7),
        duration_minutes=30,
        timezone_name="Asia/Kolkata",
        now=datetime(2030, 1, 6, 12, tzinfo=UTC),
        min_notice_hours=2,
        horizon_days=30,
    )

    assert slots == []


def test_date_override_windows_replace_weekly_windows():
    weekly = [
        WeeklyAvailabilityWindow(
            weekday=0,
            start_time=time(9),
            end_time=time(12),
        )
    ]
    overrides = [
        DateOverrideResponse(
            local_date=date(2030, 1, 7),
            is_closed=False,
            windows=[TimeWindow(start_time=time(14), end_time=time(15))],
            timezone="Asia/Kolkata",
        )
    ]

    slots = generate_candidate_slots(
        weekly_windows=weekly,
        date_overrides=overrides,
        start_date=date(2030, 1, 7),
        end_date=date(2030, 1, 7),
        duration_minutes=30,
        timezone_name="Asia/Kolkata",
        now=datetime(2030, 1, 6, 12, tzinfo=UTC),
        min_notice_hours=2,
        horizon_days=30,
    )

    assert [(slot.starts_at.hour, slot.starts_at.minute) for slot in slots] == [
        (8, 30),
        (9, 0),
    ]


def test_slot_search_omits_times_that_overlap_existing_bookings():
    windows = [
        WeeklyAvailabilityWindow(
            weekday=0,
            start_time=time(9),
            end_time=time(12),
        )
    ]
    slots = generate_candidate_slots(
        weekly_windows=windows,
        date_overrides=[],
        start_date=date(2030, 1, 7),
        end_date=date(2030, 1, 7),
        duration_minutes=60,
        timezone_name="Asia/Kolkata",
        now=datetime(2030, 1, 6, 12, tzinfo=UTC),
        min_notice_hours=2,
        horizon_days=30,
        booked_intervals=[
            (
                datetime(2030, 1, 7, 5, 30, tzinfo=UTC),
                datetime(2030, 1, 7, 6, 30, tzinfo=UTC),
            )
        ],
    )

    assert [
        slot.starts_at.astimezone(ZoneInfo("Asia/Kolkata")).time() for slot in slots
    ] == [time(9, 0), time(9, 30), time(10, 0)]


def test_slot_generation_skips_nonexistent_daylight_saving_times():
    windows = [
        WeeklyAvailabilityWindow(
            weekday=6,
            start_time=time(1),
            end_time=time(4),
        )
    ]
    slots = generate_candidate_slots(
        weekly_windows=windows,
        date_overrides=[],
        start_date=date(2024, 3, 10),
        end_date=date(2024, 3, 10),
        duration_minutes=30,
        timezone_name="America/New_York",
        now=datetime(2024, 3, 9, 0, tzinfo=UTC),
        min_notice_hours=0,
        horizon_days=30,
    )

    local_starts = [
        slot.starts_at.astimezone(ZoneInfo("America/New_York")) for slot in slots
    ]
    assert all(local_start.hour != 2 for local_start in local_starts)
