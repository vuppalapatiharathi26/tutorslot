"""Support tutor suspension cancellations, refunds, and email delivery."""

from alembic import op

revision = "0005_tutor_suspension_refunds"
down_revision = "0004_payment_webhooks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE bookings
        DROP CONSTRAINT bookings_payment_status_check,
        ADD CONSTRAINT bookings_payment_status_check
            CHECK (
                payment_status IN (
                    'unpaid',
                    'order_created',
                    'paid',
                    'refund_required',
                    'refund_pending',
                    'refunded'
                )
            ),
        ADD COLUMN cancellation_reason TEXT,
        ADD COLUMN cancellation_code TEXT
            CHECK (cancellation_code IN ('tutor_suspended')),
        ADD COLUMN refund_id TEXT UNIQUE;
        """)
    op.execute("""
        CREATE TABLE email_outbox (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tutor_id UUID NOT NULL REFERENCES tutors(id),
            booking_id UUID REFERENCES bookings(id),
            dedupe_key TEXT NOT NULL UNIQUE,
            notification_type TEXT NOT NULL
                CHECK (notification_type IN ('tutor_suspended', 'booking_cancelled')),
            recipient_email TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'sent', 'failed')),
            attempts INT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            sent_at TIMESTAMPTZ
        );
        """)
    op.execute("""
        CREATE INDEX ix_email_outbox_tutor_pending
        ON email_outbox (tutor_id, created_at)
        WHERE status IN ('pending', 'failed');
        """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS email_outbox;")
    op.execute("""
        ALTER TABLE bookings
        DROP CONSTRAINT bookings_payment_status_check,
        ADD CONSTRAINT bookings_payment_status_check
            CHECK (
                payment_status IN (
                    'unpaid',
                    'order_created',
                    'paid',
                    'refund_required'
                )
            ),
        DROP COLUMN IF EXISTS refund_id,
        DROP COLUMN IF EXISTS cancellation_code,
        DROP COLUMN IF EXISTS cancellation_reason;
        """)
