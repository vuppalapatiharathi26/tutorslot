# TutorSlot

TutorSlot is a tutor-booking platform. This repository currently provides the
Week 1 foundation: a FastAPI backend, PostgreSQL schema migrations, student
registration/login/profile endpoints, and a React frontend starter.

## Run locally without Docker

Requirements: Python 3.12, PostgreSQL, and the repository's backend virtual
environment (or install `backend/requirements.txt`).

1. In pgAdmin, connect to your local PostgreSQL server and open the Query Tool
   on the default `postgres` database. Create a dedicated app user and database:

   ```powershell
   CREATE USER tutorslot WITH PASSWORD 'choose-a-local-password';
   CREATE DATABASE tutorslot OWNER tutorslot;
   ```

2. Copy `.env.example` to `.env` if you do not already have a local `.env`.
   Set `DATABASE_URL` to use the password you chose:

   ```text
   postgresql+asyncpg://tutorslot:choose-a-local-password@localhost:5432/tutorslot
   ```

   If the password contains URL-reserved characters, percent-encode them in the
   connection URL. Keep `.env` private; it is ignored by Git.

3. From the repository root, apply the schema and create the initial owner
   account/organization:

   ```powershell
   Set-Location backend
   .\venv\Scripts\alembic.exe -c alembic.ini upgrade head
   .\venv\Scripts\python.exe -m app.scripts.seed_owner
   ```

   On an existing database, its organization owner remains authoritative.
   `OWNER_EMAIL` must match that account to run the seed command normally. If
   you are unsure of the existing owner's email, `--reset-password` resets the
   existing organization's owner (without transferring organization ownership)
   to `OWNER_PASSWORD` from `.env` and prints which email to use for login:

   ```powershell
   .\venv\Scripts\python.exe -m app.scripts.seed_owner --reset-password
   ```

   If `OWNER_EMAIL` matches a different existing account, the script refuses
   the operation rather than changing organization ownership.

4. Start the API:

   ```powershell
   .\venv\Scripts\uvicorn.exe app.main:app --reload
   ```

- API health: <http://localhost:8000/health>
- Dependency readiness: <http://localhost:8000/health/ready>
- API docs: <http://localhost:8000/docs>

The core auth and tutor-onboarding API needs PostgreSQL. MongoDB and Redis
clients are initialized for the full stack; readiness reports unavailable until
those optional local services are also running.

The API currently supports:

- `POST /api/v1/auth/register` — create a student account.
- `POST /api/v1/auth/login` — obtain a short-lived bearer access token.
- `GET /api/v1/auth/me` — read the authenticated user's profile.
- `POST /api/v1/onboarding/tutors` — register a tutor and submit an application.
- `GET /api/v1/onboarding/me` — read the authenticated tutor's application status.
- `GET /api/v1/owner/tutor-applications` — list pending applications as an organization owner.
- `POST /api/v1/owner/tutor-applications/{application_id}/decision` — approve or reject an application.

Tutor registration returns a short-lived bearer access token. In `/docs`, click
**Authorize** and enter that token to call protected tutor endpoints. The owner
uses the same `POST /api/v1/auth/login` endpoint as other account roles; public
owner registration is intentionally not exposed.

## Backend checks

With Python 3.12 and PostgreSQL available, run from the backend directory:

```powershell
python -m pip install -r requirements.txt
alembic upgrade head
pytest -q app/tests
```

CI runs the migration against PostgreSQL and the backend test suite, and builds
the frontend.

## Deployment status and limitations

No cloud deployment provider, production domain, or deployment credentials are
configured in this repository. Before a public deployment, configure
production-grade secrets and managed services. Payment processing,
refresh-token rotation, tutor reapplication, and the complete booking workflow
are not yet exposed as an end-to-end product flow.