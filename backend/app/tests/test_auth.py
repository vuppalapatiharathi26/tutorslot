from datetime import datetime, timezone
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.deps import get_db
from app.main import app


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def mappings(self):
        return self

    def one(self):
        return self.value

    def one_or_none(self):
        return self.value

    def all(self):
        return self.value


class FakeSession:
    def __init__(self):
        self.users = {}
        self.organization_id = uuid4()
        self.tutors = {}
        self.applications = {}

    def add_user(self, email, role, password_hash, full_name="Test User"):
        user = {
            "id": uuid4(),
            "email": email,
            "full_name": full_name,
            "role": role,
            "timezone": "Asia/Kolkata",
            "is_active": True,
            "created_at": datetime.now(timezone.utc),
            "password_hash": password_hash,
        }
        self.users[email] = user
        return user

    async def execute(self, statement, params=None):
        params = params or {}
        query = str(statement)
        normalized_query = " ".join(query.lower().split())

        if "from organizations limit 1" in normalized_query:
            return FakeResult(self.organization_id)

        if query.lstrip().startswith("SELECT id") and "password_hash" not in query:
            if "WHERE id = :user_id" in query:
                user = next(
                    (
                        user
                        for user in self.users.values()
                        if user["id"] == params["user_id"]
                    ),
                    None,
                )
                return FakeResult(user)
            if "FROM users" in query:
                user = self.users.get(params["email"])
                return FakeResult(user["id"] if user else None)
            user = self.users.get(params["email"])
            return FakeResult(user["id"] if user else None)

        if query.lstrip().startswith("INSERT INTO users"):
            role = "tutor" if "'tutor'" in query else "student"
            user = self.add_user(
                params["email"],
                role,
                params["password_hash"],
                params["full_name"],
            )
            user["timezone"] = params["timezone"]
            return FakeResult(user)

        if normalized_query.startswith("insert into tutors"):
            tutor = {
                "id": uuid4(),
                "user_id": params["user_id"],
                "status": "pending",
                "is_published": False,
            }
            self.tutors[tutor["id"]] = tutor
            return FakeResult(tutor)

        if normalized_query.startswith("insert into tutor_applications"):
            application = {
                "id": uuid4(),
                "tutor_id": params["tutor_id"],
                "status": "pending",
                "submitted_at": datetime.now(timezone.utc),
                "details": json.loads(params["details_snapshot"]),
            }
            self.applications[application["id"]] = application
            return FakeResult(application)

        if "password_hash" in query:
            return FakeResult(self.users.get(params["email"]))

        if "from tutor_applications as a" in normalized_query and "where a.status = 'pending'" in normalized_query:
            rows = []
            for application in self.applications.values():
                tutor = self.tutors[application["tutor_id"]]
                user = next(
                    user
                    for user in self.users.values()
                    if user["id"] == tutor["user_id"]
                )
                rows.append(
                    {
                        "application_id": application["id"],
                        "tutor_id": tutor["id"],
                        "full_name": user["full_name"],
                        "email": user["email"],
                        "submitted_at": application["submitted_at"],
                        "details": application["details"],
                    }
                )
            return FakeResult(rows)

        if normalized_query.startswith("select a.id, a.tutor_id"):
            application = self.applications.get(params["application_id"])
            if (
                application is None
                or application["status"] != "pending"
                or not any(
                    user["id"] == params["owner_id"]
                    and user["role"] == "org_owner"
                    for user in self.users.values()
                )
            ):
                return FakeResult(None)
            return FakeResult(
                {"id": application["id"], "tutor_id": application["tutor_id"]}
            )

        if normalized_query.startswith("select t.id as tutor_id"):
            tutor = next(
                (
                    tutor
                    for tutor in self.tutors.values()
                    if tutor["user_id"] == params["user_id"]
                ),
                None,
            )
            if tutor is None:
                return FakeResult(None)
            application = next(
                (
                    application
                    for application in self.applications.values()
                    if application["tutor_id"] == tutor["id"]
                ),
                None,
            )
            if application is None:
                return FakeResult(None)
            return FakeResult(
                {
                    "tutor_id": tutor["id"],
                    "tutor_status": tutor["status"],
                    "is_published": False,
                    "application_id": application["id"],
                    "application_status": application["status"],
                    "submitted_at": application["submitted_at"],
                    "decided_at": None,
                    "decision_note": None,
                }
            )

        if normalized_query.startswith("update tutor_applications"):
            application = self.applications[params["application_id"]]
            application["status"] = params["application_status"]
            return FakeResult(None)

        if normalized_query.startswith("update tutors"):
            tutor = self.tutors[params["tutor_id"]]
            tutor["status"] = params["tutor_status"]
            return FakeResult(None)

        raise AssertionError(f"Unexpected query: {query}")

    async def commit(self):
        pass

    async def rollback(self):
        pass


@pytest.fixture
def fake_session():
    return FakeSession()


@pytest.fixture
def client(fake_session):

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_register_login_and_get_profile(client):
    registered = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "  Ada Tutor  ",
            "email": " ADA@example.com ",
            "password": "a-secure-password",
        },
    )

    assert registered.status_code == 201
    assert registered.json()["email"] == "ada@example.com"
    assert registered.json()["full_name"] == "Ada Tutor"

    logged_in = client.post(
        "/api/v1/auth/login",
        json={"email": "ADA@example.com", "password": "a-secure-password"},
    )

    assert logged_in.status_code == 200
    assert logged_in.json()["token_type"] == "bearer"
    assert logged_in.json()["expires_in"] > 0

    profile = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {logged_in.json()['access_token']}"},
    )

    assert profile.status_code == 200
    assert profile.json()["email"] == "ada@example.com"
    assert profile.json()["role"] == "student"


def test_login_rejects_invalid_password(client):
    client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Ada Tutor",
            "email": "ada@example.com",
            "password": "a-secure-password",
        },
    )

    response = client.post(
        "/api/v1/auth/login",
        json={"email": "ada@example.com", "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


def test_frontend_origin_is_allowed(client):
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_tutor_can_register_and_check_application(client):
    registration = client.post(
        "/api/v1/onboarding/tutors",
        json={
            "full_name": "Taylor Tutor",
            "email": "taylor@example.com",
            "password": "a-secure-password",
            "headline": "Experienced math tutor",
            "bio": "I help students build confidence and master mathematics.",
            "hourly_rate_paise": 150000,
            "languages": ["English"],
        },
    )

    assert registration.status_code == 201
    assert registration.json()["role"] == "tutor"
    assert registration.json()["application_status"] == "pending"
    assert registration.json()["token_type"] == "bearer"
    assert registration.json()["access_token"]

    application = client.get(
        "/api/v1/onboarding/me",
        headers={"Authorization": f"Bearer {registration.json()['access_token']}"},
    )
    assert application.status_code == 200
    assert application.json()["tutor_status"] == "pending"
    assert application.json()["application_status"] == "pending"


def test_owner_can_review_tutor_application(client, fake_session):
    owner = fake_session.add_user(
        "owner@example.com",
        "org_owner",
        hash_password_for_test(),
    )
    tutor = fake_session.add_user(
        "taylor@example.com",
        "tutor",
        hash_password_for_test(),
    )
    tutor_row = {"id": uuid4(), "user_id": tutor["id"], "status": "pending"}
    fake_session.tutors[tutor_row["id"]] = tutor_row
    application = {
        "id": uuid4(),
        "tutor_id": tutor_row["id"],
        "status": "pending",
        "submitted_at": datetime.now(timezone.utc),
        "details": {"headline": "Experienced math tutor"},
    }
    fake_session.applications[application["id"]] = application

    logged_in = client.post(
        "/api/v1/auth/login",
        json={"email": owner["email"], "password": "a-secure-password"},
    )
    assert logged_in.status_code == 200

    response = client.post(
        f"/api/v1/owner/tutor-applications/{application['id']}/decision",
        json={"status": "approved"},
        headers={"Authorization": f"Bearer {logged_in.json()['access_token']}"},
    )

    assert response.status_code == 200
    assert response.json()["application_status"] == "approved"
    assert response.json()["tutor_status"] == "active"
    assert application["status"] == "approved"
    assert tutor_row["status"] == "active"


def test_student_cannot_list_owner_applications(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "A Student",
            "email": "student@example.com",
            "password": "a-secure-password",
        },
    )
    assert registration.status_code == 201

    logged_in = client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.com", "password": "a-secure-password"},
    )
    response = client.get(
        "/api/v1/owner/tutor-applications",
        headers={"Authorization": f"Bearer {logged_in.json()['access_token']}"},
    )

    assert response.status_code == 403


def hash_password_for_test():
    from app.core.security import hash_password

    return hash_password("a-secure-password")
