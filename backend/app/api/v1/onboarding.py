import json

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user, get_db
from app.core.security import create_access_token, hash_password
from app.schemas.onboarding import (
    TutorRegistrationRequest,
    TutorRegistrationResponse,
)

router = APIRouter(prefix="/onboarding", tags=["Tutor onboarding"])


@router.post(
    "/tutors",
    response_model=TutorRegistrationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_tutor(
    data: TutorRegistrationRequest,
    session: AsyncSession = Depends(get_db),
):
    organization_id = (
        await session.execute(text("SELECT id FROM organizations LIMIT 1"))
    ).scalar_one_or_none()
    if organization_id is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tutor registration is not configured yet",
        )

    existing_user = await session.execute(
        text("SELECT id FROM users WHERE lower(email) = :email"),
        {"email": data.email},
    )
    if existing_user.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    details = data.model_dump(
        exclude={"password", "email", "full_name", "timezone"}
    )
    try:
        user = (
            await session.execute(
                text("""
                    INSERT INTO users (
                        email, password_hash, full_name, role, timezone
                    )
                    VALUES (
                        :email, :password_hash, :full_name, 'tutor', :timezone
                    )
                    RETURNING id
                """),
                {
                    "email": data.email,
                    "password_hash": hash_password(data.password),
                    "full_name": data.full_name,
                    "timezone": data.timezone,
                },
            )
        ).mappings().one()

        tutor = (
            await session.execute(
                text("""
                    INSERT INTO tutors (
                        user_id, org_id, hourly_rate_paise, headline, bio,
                        languages, qualifications, experience_years, work_history
                    )
                    VALUES (
                        :user_id, :org_id, :hourly_rate_paise, :headline, :bio,
                        :languages, :qualifications, :experience_years,
                        CAST(:work_history AS jsonb)
                    )
                    RETURNING id
                """),
                {
                    "user_id": user["id"],
                    "org_id": organization_id,
                    "hourly_rate_paise": data.hourly_rate_paise,
                    "headline": data.headline,
                    "bio": data.bio,
                    "languages": data.languages,
                    "qualifications": data.qualifications,
                    "experience_years": data.experience_years,
                    "work_history": json.dumps(data.work_history),
                },
            )
        ).mappings().one()

        application = (
            await session.execute(
                text("""
                    INSERT INTO tutor_applications (
                        tutor_id, attempt_no, details_snapshot
                    )
                    VALUES (
                        :tutor_id, 1, CAST(:details_snapshot AS jsonb)
                    )
                    RETURNING id
                """),
                {
                    "tutor_id": tutor["id"],
                    "details_snapshot": json.dumps(details),
                },
            )
        ).mappings().one()
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    return TutorRegistrationResponse(
        user_id=user["id"],
        tutor_id=tutor["id"],
        application_id=application["id"],
        email=data.email,
        access_token=create_access_token(str(user["id"]), "tutor"),
        expires_in=settings.ACCESS_TOKEN_MINUTES * 60,
    )


@router.get("/me")
async def get_tutor_application(
    current_user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    if current_user.role != "tutor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tutor account required",
        )

    result = await session.execute(
        text("""
            SELECT
                t.id AS tutor_id,
                t.status AS tutor_status,
                t.is_published,
                a.id AS application_id,
                a.status AS application_status,
                a.submitted_at,
                a.decided_at,
                a.decision_note
            FROM tutors AS t
            LEFT JOIN tutor_applications AS a ON a.tutor_id = t.id
            WHERE t.user_id = :user_id
            ORDER BY a.attempt_no DESC
            LIMIT 1
        """),
        {"user_id": current_user.id},
    )
    application = result.mappings().one_or_none()
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tutor application not found",
        )
    return dict(application)