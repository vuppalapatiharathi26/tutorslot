 
"""people and onboarding
 
Revision ID: 0001
"""
 
from alembic import op
 
 
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None
 
 
def upgrade() -> None:
 
    # 1. PostgreSQL extension
    op.execute("""
        CREATE EXTENSION IF NOT EXISTS btree_gist;
    """)
 
    # 2. Users
    op.execute("""
        CREATE TABLE users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            full_name TEXT NOT NULL,
            phone TEXT,
            role TEXT NOT NULL
                CHECK (role IN ('student', 'tutor', 'org_owner')),
            timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
    """)
 
    op.execute("""
        CREATE UNIQUE INDEX ux_users_email
        ON users (lower(email));
    """)
 
    op.execute("""
        CREATE UNIQUE INDEX ux_users_tutor_phone
        ON users (phone)
        WHERE role = 'tutor' AND phone IS NOT NULL;
    """)
 
    # 3. Refresh tokens
    op.execute("""
        CREATE TABLE refresh_tokens (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL
                REFERENCES users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ
        );
    """)
 
    # 4. Password reset tokens
    op.execute("""
        CREATE TABLE password_reset_tokens (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL
                REFERENCES users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            used_at TIMESTAMPTZ
        );
    """)
 
    # 5. Organizations
    op.execute("""
        CREATE TABLE organizations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name TEXT NOT NULL,
            owner_id UUID NOT NULL REFERENCES users(id),
            commission_bps INT NOT NULL DEFAULT 1000
                CHECK (commission_bps BETWEEN 0 AND 5000),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
    """)
 
    op.execute("""
        CREATE UNIQUE INDEX ux_single_organization
        ON organizations ((TRUE));
    """)
 
    # 6. Subjects
    op.execute("""
        CREATE TABLE subjects (
            id SERIAL PRIMARY KEY,
            name TEXT UNIQUE NOT NULL
        );
    """)
 
    # 7. Tutors
    op.execute("""
        CREATE TABLE tutors (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID UNIQUE NOT NULL REFERENCES users(id),
            org_id UUID NOT NULL REFERENCES organizations(id),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (
                    status IN (
                        'pending',
                        'active',
                        'rejected',
                        'suspended'
                    )
                ),
            status_reason TEXT,
            headline TEXT,
            bio TEXT,
            hourly_rate_paise INT NOT NULL
                CHECK (hourly_rate_paise >= 0),
            languages TEXT[] NOT NULL DEFAULT '{}',
            qualifications TEXT,
            experience_years SMALLINT
                CHECK (experience_years >= 0),
            work_history JSONB NOT NULL DEFAULT '[]',
            is_published BOOLEAN NOT NULL DEFAULT FALSE,
            rejection_count SMALLINT NOT NULL DEFAULT 0,
            locked_until TIMESTAMPTZ,
            rating_avg NUMERIC(3,2),
            rating_count INT NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (NOT is_published OR status = 'active')
        );
    """)
 
    op.execute("""
        CREATE INDEX ix_tutors_listing
        ON tutors (status, is_published);
    """)
 
    # 8. Tutor subjects
    op.execute("""
        CREATE TABLE tutor_subjects (
            tutor_id UUID REFERENCES tutors(id) ON DELETE CASCADE,
            subject_id INT REFERENCES subjects(id),
            PRIMARY KEY (tutor_id, subject_id)
        );
    """)
 
    op.execute("""
        CREATE INDEX ix_tutor_subjects_subject
        ON tutor_subjects (subject_id);
    """)
 
    # 9. Tutor applications
    op.execute("""
        CREATE TABLE tutor_applications (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tutor_id UUID NOT NULL
                REFERENCES tutors(id) ON DELETE CASCADE,
            attempt_no SMALLINT NOT NULL,
            details_snapshot JSONB NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (
                    status IN ('pending', 'approved', 'rejected')
                ),
            submitted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            decided_by UUID REFERENCES users(id),
            decided_at TIMESTAMPTZ,
            decision_note TEXT,
            UNIQUE (tutor_id, attempt_no),
            CHECK (
                status = 'pending' OR decided_at IS NOT NULL
            ),
            CHECK (
                status <> 'rejected'
                OR length(btrim(coalesce(decision_note, ''))) >= 10
            )
        );
    """)
 
    op.execute("""
        CREATE UNIQUE INDEX ux_one_pending_application
        ON tutor_applications (tutor_id)
        WHERE status = 'pending';
    """)
 
    # 10. Tutor documents
    op.execute("""
        CREATE TABLE tutor_documents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tutor_id UUID NOT NULL
                REFERENCES tutors(id) ON DELETE CASCADE,
            application_id UUID REFERENCES tutor_applications(id),
            kind TEXT NOT NULL DEFAULT 'certificate'
                CHECK (kind IN ('certificate')),
            storage_key TEXT NOT NULL UNIQUE,
            content_type TEXT NOT NULL
                CHECK (content_type IN ('image/jpeg', 'image/png')),
            size_bytes INT NOT NULL
                CHECK (size_bytes BETWEEN 1 AND 5242880),
            uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
    """)
 
 
def downgrade() -> None:
 
    # Drop tables in reverse dependency order
    op.execute("DROP TABLE IF EXISTS tutor_documents;")
    op.execute("DROP TABLE IF EXISTS tutor_applications;")
    op.execute("DROP TABLE IF EXISTS tutor_subjects;")
    op.execute("DROP TABLE IF EXISTS tutors;")
    op.execute("DROP TABLE IF EXISTS subjects;")
    op.execute("DROP TABLE IF EXISTS organizations;")
    op.execute("DROP TABLE IF EXISTS password_reset_tokens;")
    op.execute("DROP TABLE IF EXISTS refresh_tokens;")
    op.execute("DROP TABLE IF EXISTS users;")
 