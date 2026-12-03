"""Add booking holds and reservation conflict constraints."""

from alembic import op


revision = "0003_bookings"
down_revision = "0002_availability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE bookings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tutor_id UUID NOT NULL REFERENCES tutors(id),
            student_id UUID NOT NULL REFERENCES users(id),
            starts_at TIMESTAMPTZ NOT NULL,
            ends_at TIMESTAMPTZ NOT NULL,
            tutor_occupied_until TIMESTAMPTZ NOT NULL,
            duration_minutes SMALLINT NOT NULL
                CHECK (duration_minutes IN (30, 60, 90)),
            hourly_rate_paise INT NOT NULL CHECK (hourly_rate_paise > 0),
            amount_due_paise INT NOT NULL CHECK (amount_due_paise > 0),
            tutor_buffer_minutes SMALLINT NOT NULL DEFAULT 0
                CHECK (tutor_buffer_minutes BETWEEN 0 AND 60),
            status TEXT NOT NULL DEFAULT 'pending_payment'
                CHECK (
                    status IN (
                        'pending_payment',
                        'confirmed',
                        'expired',
                        'cancelled'
                    )
                ),
            hold_expires_at TIMESTAMPTZ,
            payment_order_id TEXT UNIQUE,
            payment_id TEXT UNIQUE,
            idempotency_key TEXT NOT NULL,
            request_hash TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (starts_at < ends_at),
            CHECK (ends_at <= tutor_occupied_until),
            CHECK (
                status <> 'pending_payment' OR hold_expires_at IS NOT NULL
            ),
            CONSTRAINT ux_bookings_student_idempotency
                UNIQUE (student_id, idempotency_key),
            CONSTRAINT ex_bookings_tutor_time
                EXCLUDE USING gist (
                    tutor_id WITH =,
                    (tstzrange(starts_at, tutor_occupied_until, '[)')) WITH &&
                )
                WHERE (status IN ('pending_payment', 'confirmed')),
            CONSTRAINT ex_bookings_student_time
                EXCLUDE USING gist (
                    student_id WITH =,
                    (tstzrange(starts_at, ends_at, '[)')) WITH &&
                )
                WHERE (status IN ('pending_payment', 'confirmed'))
        );
    """
    )
    op.execute(
        """
        CREATE INDEX ix_bookings_student_schedule
        ON bookings (student_id, starts_at DESC);
    """
    )
    op.execute(
        """
        CREATE INDEX ix_bookings_tutor_schedule
        ON bookings (tutor_id, starts_at DESC);
    """
    )
    op.execute(
        """
        CREATE INDEX ix_bookings_expiring_holds
        ON bookings (hold_expires_at)
        WHERE status = 'pending_payment';
    """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS bookings;")
