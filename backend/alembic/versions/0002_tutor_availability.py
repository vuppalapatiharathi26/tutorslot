"""Add weekly tutor availability and date overrides."""

from alembic import op


revision = "0002_availability"
down_revision = "63faa98bffeb"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE tutor_weekly_availability (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tutor_id UUID NOT NULL
                REFERENCES tutors(id) ON DELETE CASCADE,
            weekday SMALLINT NOT NULL CHECK (weekday BETWEEN 0 AND 6),
            start_time TIME NOT NULL,
            end_time TIME NOT NULL,
            CHECK (start_time < end_time),
            UNIQUE (tutor_id, weekday, start_time)
        );
    """
    )
    op.execute(
        """
        CREATE INDEX ix_tutor_weekly_availability_lookup
        ON tutor_weekly_availability (tutor_id, weekday, start_time);
    """
    )
    op.execute(
        """
        CREATE TABLE tutor_availability_overrides (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tutor_id UUID NOT NULL
                REFERENCES tutors(id) ON DELETE CASCADE,
            local_date DATE NOT NULL,
            is_closed BOOLEAN NOT NULL DEFAULT FALSE,
            start_time TIME,
            end_time TIME,
            CHECK (
                (is_closed AND start_time IS NULL AND end_time IS NULL)
                OR (
                    NOT is_closed
                    AND start_time IS NOT NULL
                    AND end_time IS NOT NULL
                    AND start_time < end_time
                )
            ),
            UNIQUE (tutor_id, local_date, start_time)
        );
    """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX ux_tutor_availability_closed_override
        ON tutor_availability_overrides (tutor_id, local_date)
        WHERE is_closed = TRUE;
    """
    )
    op.execute(
        """
        CREATE INDEX ix_tutor_availability_override_lookup
        ON tutor_availability_overrides (tutor_id, local_date);
    """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tutor_availability_overrides;")
    op.execute("DROP TABLE IF EXISTS tutor_weekly_availability;")
