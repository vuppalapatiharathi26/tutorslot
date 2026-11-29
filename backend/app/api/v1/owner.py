from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import CurrentUser, get_db, require_role
from app.schemas.onboarding import (
    ApplicationDecisionRequest,
    ApplicationDecisionResponse,
    TutorApplicationListItem,
)

router = APIRouter(prefix="/owner", tags=["Organization owner"])


@router.get(
    "/tutor-applications",
    response_model=list[TutorApplicationListItem],
)
async def list_tutor_applications(
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text("""
            SELECT
                a.id AS application_id,
                t.id AS tutor_id,
                u.full_name,
                u.email,
                a.submitted_at,
                a.details_snapshot AS details
            FROM tutor_applications AS a
            JOIN tutors AS t ON t.id = a.tutor_id
            JOIN users AS u ON u.id = t.user_id
            JOIN organizations AS o ON o.id = t.org_id
            WHERE a.status = 'pending' AND o.owner_id = :owner_id
            ORDER BY a.submitted_at
        """),
        {"owner_id": current_user.id},
    )
    return [TutorApplicationListItem(**dict(row)) for row in result.mappings().all()]


@router.post(
    "/tutor-applications/{application_id}/decision",
    response_model=ApplicationDecisionResponse,
)
async def decide_tutor_application(
    application_id: UUID,
    data: ApplicationDecisionRequest,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    if data.status == "rejected" and data.decision_note is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A rejection reason of at least 10 characters is required",
        )

    application = (
        await session.execute(
            text("""
                SELECT a.id, a.tutor_id
                FROM tutor_applications AS a
                JOIN tutors AS t ON t.id = a.tutor_id
                JOIN organizations AS o ON o.id = t.org_id
                WHERE a.id = :application_id
                  AND a.status = 'pending'
                  AND o.owner_id = :owner_id
                FOR UPDATE OF a
            """),
            {"application_id": application_id, "owner_id": current_user.id},
        )
    ).mappings().one_or_none()
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pending tutor application not found",
        )

    tutor_status = "active" if data.status == "approved" else "rejected"
    await session.execute(
        text("""
            UPDATE tutor_applications
            SET status = :application_status,
                decided_by = :owner_id,
                decided_at = now(),
                decision_note = :decision_note
            WHERE id = :application_id
        """),
        {
            "application_status": data.status,
            "owner_id": current_user.id,
            "decision_note": data.decision_note,
            "application_id": application_id,
        },
    )
    await session.execute(
        text("""
            UPDATE tutors
            SET status = :tutor_status,
                status_reason = :status_reason,
                is_published = CASE
                    WHEN :tutor_status = 'rejected' THEN FALSE
                    ELSE is_published
                END
            WHERE id = :tutor_id
        """),
        {
            "tutor_status": tutor_status,
            "status_reason": data.decision_note if tutor_status == "rejected" else None,
            "tutor_id": application["tutor_id"],
        },
    )
    await session.commit()

    return ApplicationDecisionResponse(
        application_id=application_id,
        application_status=data.status,
        tutor_status=tutor_status,
    )