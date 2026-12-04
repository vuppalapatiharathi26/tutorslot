"""Track payment state and verified provider webhook events."""

from alembic import op


revision = "0004_payment_webhooks"
down_revision = "0003_bookings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE bookings
        ADD COLUMN payment_status TEXT NOT NULL DEFAULT 'unpaid'
            CHECK (
                payment_status IN (
                    'unpaid',
                    'order_created',
                    'paid',
                    'refund_required'
                )
            ),
        ADD COLUMN paid_at TIMESTAMPTZ;
    """
    )
    op.execute(
        """
        CREATE TABLE payment_webhook_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            provider_event_id TEXT NOT NULL UNIQUE,
            event_type TEXT NOT NULL,
            booking_id UUID REFERENCES bookings(id),
            payment_id TEXT,
            outcome TEXT NOT NULL DEFAULT 'received'
                CHECK (
                    outcome IN (
                        'received',
                        'processed',
                        'duplicate',
                        'ignored',
                        'unmatched',
                        'refund_required',
                        'review_required'
                    )
                ),
            payload_sha256 TEXT NOT NULL,
            received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            processed_at TIMESTAMPTZ
        );
    """
    )
    op.execute(
        """
        CREATE INDEX ix_payment_webhook_events_review
        ON payment_webhook_events (outcome, received_at DESC)
        WHERE outcome IN ('refund_required', 'review_required');
    """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS payment_webhook_events;")
    op.execute(
        """
        ALTER TABLE bookings
        DROP COLUMN IF EXISTS paid_at,
        DROP COLUMN IF EXISTS payment_status;
    """
    )
