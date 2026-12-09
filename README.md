# TutorSlot

TutorSlot is a tutor-booking platform. The repository currently provides a
FastAPI backend with authentication, tutor onboarding and review, tutor
discovery and profile management, PostgreSQL migrations, and a React frontend
starter.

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
- `GET /api/v1/owner/tutors` — list tutor accounts and any failed refund/email operations.
- `POST /api/v1/owner/tutors/{tutor_id}/suspend` — suspend a tutor, cancel future lessons, release holds, request refunds, and queue emails.
- `POST /api/v1/owner/tutors/{tutor_id}/reinstate` — restore tutor access without republishing the profile or restoring cancelled lessons.
- `POST /api/v1/owner/tutors/{tutor_id}/refunds/retry` and `/notifications/retry` — retry failed operations.
- `GET /api/v1/subjects` and `POST /api/v1/owner/subjects` — browse and manage the subject catalog.
- `GET /api/v1/tutors` and `GET /api/v1/tutors/{tutor_id}` — discover published tutor profiles.
- `GET /api/v1/tutors/me` and `PATCH /api/v1/tutors/me` — read or update the authenticated tutor's profile.
- `PUT /api/v1/tutors/me/subjects` — replace the authenticated tutor's subject list.
- `GET /api/v1/tutors/me/availability` and `PUT /api/v1/tutors/me/availability` — read or replace weekly availability.
- `GET /api/v1/tutors/me/availability/exceptions` — list date-specific schedule overrides.
- `PUT`/`DELETE /api/v1/tutors/me/availability/exceptions/{local_date}` — add or remove a closed date or replacement schedule.
- `GET /api/v1/tutors/{tutor_id}/slots` — find candidate slots for 30-, 60-, or 90-minute lessons.
- `POST /api/v1/bookings/holds` — a student places a 10-minute hold on an available slot; send an `Idempotency-Key` header.
- `GET /api/v1/bookings/me` — a student or tutor lists their own bookings and holds.
- `POST /api/v1/bookings/{booking_id}/payment-order` — create or reuse the Razorpay order for a student's active hold.
- `POST /api/v1/bookings/{booking_id}/verify-payment` — verify the Razorpay Checkout signature and payment status before confirming the booking.
- `POST /api/v1/webhooks/razorpay` — validate Razorpay signatures and confirm captured payments.
- `GET /api/v1/owner/payments/review` — list late captures, unmatched events, and payment events requiring review.

Tutor profiles are private until an organization owner approves the application
and the tutor publishes their profile. Public tutor discovery only returns
approved, published profiles. Weekly availability is entered in the tutor's
account timezone (weekdays are Monday=0 through Sunday=6); weekly schedule
updates replace the existing windows. One-off date overrides replace that
day's weekly schedule, and deleting an override restores the weekly schedule.
Slot search returns UTC timestamps, uses 30-minute start increments, and
applies the configured minimum notice and booking horizon. It excludes active
booking holds and confirmed bookings. Booking holds snapshot the tutor's rate,
expire after the configured hold period, and are protected against overlapping
tutor/student bookings by PostgreSQL constraints. Payment orders use integer
paise and INR. Booking confirmation requires server verification of a captured
Razorpay payment, either through the signed Checkout response plus a provider
API lookup or the signed `payment.captured` webhook. This avoids leaving a
captured payment stuck in `pending_payment` if a webhook is delayed. Late
payment captures are flagged for owner review rather than silently confirming
an expired hold, except for tutor-suspension cancellations, which automatically
request a refund.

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
production-grade secrets and managed services. Cancellation/refunds,
refresh-token rotation, and tutor reapplication are not yet exposed as
end-to-end product flows outside the tutor-suspension workflow.

Configure `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and
`RAZORPAY_WEBHOOK_SECRET` in the private `.env` file. Configure Razorpay to send
the `payment.captured`, `refund.processed`, and `refund.failed` webhooks to
`/api/v1/webhooks/razorpay` and use the same webhook secret locally and in the
provider dashboard.

## Frontend

The React/Vite client uses the live API contracts; it does not invent mock
catalog or booking data. Start the backend and then run the frontend in a
separate terminal:

```powershell
Set-Location frontend
npm install
npm run dev
```

By default, Vite proxies `/api` and `/health` to
`http://127.0.0.1:8081`, matching the local API port. If you run the API on a
different port (for example, Uvicorn's default port 8000), create
`frontend/.env.local` with its origin, then restart Vite. Keeping the API URL
relative makes the dev proxy avoid browser CORS configuration:

```text
VITE_API_PROXY_TARGET=http://127.0.0.1:8000
```

The health-check URL is proxied to the same origin. For a deployed frontend
without the Vite proxy, set `VITE_API_BASE_URL` to the full API root instead.
Build and type-check the client with `npm run build`.

The UI supports student signup and tutor discovery → slot search → booking hold
→ Razorpay checkout, tutor application/profile/subjects/availability, and owner
application/catalog/payment review and tutor account management. Tutor
discovery requires an approved and published tutor profile. Booking confirmation
remains controlled by the verified Razorpay webhook; a successful browser
checkout alone does not confirm a booking. Owner suspension cancels future
confirmed lessons, requests full refunds for captured payments, releases unpaid
holds, and emails affected tutors and students. Students can also cancel
confirmed lessons at least 24 hours before the start time and request a full
refund for captured payments.

Students can open a tutor card's profile view, which loads the current public
profile from `GET /api/v1/tutors/{tutor_id}`. Tutors can use **View my profile**
to load their full profile from `GET /api/v1/tutors/me`. The tutor's
**Pause profile** control sets `is_published` to false: this hides the profile
from discovery and prevents new booking holds, but does not disable tutor login,
change the tutor's account status, or cancel existing lessons and active holds.
It is a visibility pause, not an account suspension.

Organization owners can manage tutor accounts from **Tutor accounts**. Suspending
an active tutor sets the tutor status to `suspended`, unpublishes the profile,
cancels future confirmed lessons, releases pending payment holds, and requests a
full Razorpay refund for each paid lesson. Past lessons are unchanged. Refund
processing can take time; the student and tutor dashboards show cancellation
details, and Razorpay refund webhooks update the payment status. Failed automatic
refunds or emails are visible to the owner and can be retried from that view.
Reinstating a tutor does not restore cancelled lessons or republish their
profile. The tutor must publish the profile again.

Suspension notices are sent through SMTP. Configure the following variables in
the repository-root `.env` file (credentials must remain out of source control):

```text
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_FROM=no-reply@example.com
SMTP_USERNAME=...
SMTP_PASSWORD=...
SMTP_STARTTLS=true
SMTP_USE_SSL=false
```

After a confirmed lesson ends, the tutor can select **Mark student missed** in
the tutor dashboard. This records the attendance status on the booking, shows
it in both dashboards, and sends email alerts to the student and tutor through
the SMTP outbox. Attendance recording does not change payment or refund status.
If an email cannot be delivered, the alert is retained for retry by the
organization owner from **Tutor accounts**.

Students can browse lesson history in **My lessons** using **Load older
lessons**. They can cancel a confirmed lesson at least 24 hours before it
starts; paid lessons trigger a full Razorpay refund request, and the student and
tutor receive email notifications. Active unpaid booking holds can also be
cancelled. A payment captured while a hold is being cancelled is routed to the
refund flow. Failed refunds or emails can be retried by the organization owner.

Apply pending migrations before using these features:
`cd backend; python -m alembic upgrade head`.

Student registration is available at `/register`. It sends
`POST /api/v1/auth/register`, then signs the new student in through
`POST /api/v1/auth/login` because registration itself does not return a token.
An active booking hold is restored from `GET /api/v1/bookings/me` after a
student signs back in, so they can resume payment before it expires. Expired
holds can no longer be paid, but the student can start a new booking from the
lesson list.

After Razorpay Checkout reports success, the frontend sends the returned
payment/order/signature values to the backend verification endpoint. The
backend verifies the signature and fetches the payment from Razorpay; only a
captured payment on the matching active booking confirms the lesson. The tutor
dashboard refreshes its booking list periodically so the confirmed lesson
appears without requiring the tutor to sign out and back in.