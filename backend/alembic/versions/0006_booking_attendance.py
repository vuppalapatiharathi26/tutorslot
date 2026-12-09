"""Track student no-shows and allow attendance email notifications."""

from alembic import op

revision = "0006_booking_attendance"
down_revision = "0005_tutor_suspension_refunds"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE bookings
        ADD COLUMN attendance_status TEXT NOT NULL DEFAULT 'not_recorded'
            CHECK (attendance_status IN ('not_recorded', 'student_missed'));
        """)
    op.execute("""
        ALTER TABLE email_outbox
        DROP CONSTRAINT email_outbox_notification_type_check,
        ADD CONSTRAINT email_outbox_notification_type_check
            CHECK (
                notification_type IN (
                    'tutor_suspended',
                    'booking_cancelled',
                    'student_missed'
                )
            );
        """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE email_outbox
        DROP CONSTRAINT email_outbox_notification_type_check,
        ADD CONSTRAINT email_outbox_notification_type_check
            CHECK (
                notification_type IN ('tutor_suspended', 'booking_cancelled')
            );
        """)
    op.execute("""
        ALTER TABLE bookings
        DROP COLUMN IF EXISTS attendance_status;
        """)
