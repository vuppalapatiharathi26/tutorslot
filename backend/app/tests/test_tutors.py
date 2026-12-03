from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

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


class FakeSession:
    def __init__(self, tutor_status="active", is_published=False):
        self.user_id = uuid4()
        self.tutor_id = uuid4()
        self.user = {
            "id": self.user_id,
            "email": "tutor@example.com",
            "full_name": "Test Tutor",
            "role": "tutor",
            "is_active": True,
            "timezone": "Asia/Kolkata",
        }
        self.tutor = {
            "id": self.tutor_id,
            "status": tutor_status,
            "is_published": is_published,
            "headline": "Experienced math tutor",
            "bio": "I help students build confidence in mathematics.",
            "hourly_rate_paise": 150000,
            "languages": ["English"],
            "qualifications": None,
            "experience_years": 5,
            "rating_avg": None,
            "rating_count": 0,
            "subjects": [],
        }
        self.commit_count = 0

    async def execute(self, statement, params=None):
        query = " ".join(str(statement).lower().split())
        params = params or {}

        if query.startswith(
            "select id, email, full_name, role, is_active, timezone from users"
        ):
            return FakeResult(self.user)
        if query.startswith("select id, status from tutors"):
            return FakeResult({"id": self.tutor_id, "status": self.tutor["status"]})
        if query.startswith("update tutors set"):
            for field in (
                "headline",
                "bio",
                "hourly_rate_paise",
                "languages",
                "qualifications",
                "experience_years",
                "is_published",
            ):
                if field in params:
                    self.tutor[field] = params[field]
            return FakeResult(None)
        if "from tutors as t" in query and "where t.user_id = :user_id" in query:
            return FakeResult(self._profile())
        if "from tutors as t" in query and "where t.status = 'active'" in query:
            if self.tutor["status"] == "active" and self.tutor["is_published"]:
                return FakeResult([self._profile()])
            return FakeResult([])
        raise AssertionError(f"Unexpected query: {query}")

    def _profile(self):
        return {
            "tutor_id": self.tutor_id,
            "full_name": self.user["full_name"],
            "headline": self.tutor["headline"],
            "bio": self.tutor["bio"],
            "hourly_rate_paise": self.tutor["hourly_rate_paise"],
            "languages": self.tutor["languages"],
            "qualifications": self.tutor["qualifications"],
            "experience_years": self.tutor["experience_years"],
            "subjects": self.tutor["subjects"],
            "rating_avg": self.tutor["rating_avg"],
            "rating_count": self.tutor["rating_count"],
            "tutor_status": self.tutor["status"],
            "is_published": self.tutor["is_published"],
        }

    async def commit(self):
        self.commit_count += 1

    async def rollback(self):
        pass


@pytest.fixture
def api_client():
    fake_session = FakeSession()

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(fake_session.user_id), "tutor")
    try:
        with TestClient(app) as client:
            yield client, fake_session, {"Authorization": f"Bearer {token}"}
    finally:
        app.dependency_overrides.clear()


def test_tutor_can_update_profile_and_publish_after_approval(api_client):
    client, session, headers = api_client

    response = client.patch(
        "/api/v1/tutors/me",
        headers=headers,
        json={
            "headline": "  Patient algebra tutor ",
            "is_published": True,
        },
    )

    assert response.status_code == 200
    assert response.json()["headline"] == "Patient algebra tutor"
    assert response.json()["is_published"] is True
    assert session.commit_count == 1


def test_pending_tutor_cannot_publish_profile():
    fake_session = FakeSession(tutor_status="pending")

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token(str(fake_session.user_id), "tutor")
    try:
        with TestClient(app) as client:
            response = client.patch(
                "/api/v1/tutors/me",
                headers={"Authorization": f"Bearer {token}"},
                json={"is_published": True},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert fake_session.commit_count == 0


def test_public_directory_excludes_unpublished_tutor():
    fake_session = FakeSession(is_published=False)

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/tutors")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == []
