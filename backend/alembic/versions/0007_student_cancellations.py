"""Support student cancellations and cancellation notification emails."""

from alembic import op

revision = "0007_student_cancellations"
down_revision = "0006_booking_attendance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE bookings
        DROP CONSTRAINT bookings_cancellation_code_check,
        ADD CONSTRAINT bookings_cancellation_code_check
            CHECK (cancellation_code IN ('tutor_suspended', 'student_cancelled'));
        """)
    op.execute("""
        ALTER TABLE email_outbox
        DROP CONSTRAINT email_outbox_notification_type_check,
        ADD CONSTRAINT email_outbox_notification_type_check
            CHECK (
                notification_type IN (
                    'tutor_suspended',
                    'booking_cancelled',
                    'student_missed',
                    'student_cancelled'
                )
            );
        """)


def downgrade() -> None:
    op.execute("""
        UPDATE email_outbox
        SET notification_type = 'booking_cancelled'
        WHERE notification_type = 'student_cancelled';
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
    op.execute("""
        UPDATE bookings
        SET cancellation_code = NULL
        WHERE cancellation_code = 'student_cancelled';
        """)
    op.execute("""
        ALTER TABLE bookings
        DROP CONSTRAINT bookings_cancellation_code_check,
        ADD CONSTRAINT bookings_cancellation_code_check
            CHECK (cancellation_code IN ('tutor_suspended'));
        """)
