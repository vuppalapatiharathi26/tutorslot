from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import CurrentUser, get_db, require_role
from app.schemas.tutors import (
    MyTutorProfileResponse,
    SubjectCreateRequest,
    SubjectResponse,
    TutorProfileResponse,
    TutorProfileUpdateRequest,
    TutorSubjectsUpdateRequest,
)

router = APIRouter(tags=["Tutors and subjects"])

PROFILE_COLUMNS = """
    t.id AS tutor_id,
    u.full_name,
    t.headline,
    t.bio,
    t.hourly_rate_paise,
    t.languages,
    t.qualifications,
    t.experience_years,
    COALESCE(
        array_agg(s.name ORDER BY s.name)
            FILTER (WHERE s.id IS NOT NULL),
        ARRAY[]::text[]
    ) AS subjects,
    t.rating_avg,
    t.rating_count
"""
PROFILE_FROM = """
    FROM tutors AS t
    JOIN users AS u ON u.id = t.user_id
    LEFT JOIN tutor_subjects AS ts ON ts.tutor_id = t.id
    LEFT JOIN subjects AS s ON s.id = ts.subject_id
"""


@router.get("/subjects", response_model=list[SubjectResponse])
async def list_subjects(session: AsyncSession = Depends(get_db)):
    result = await session.execute(text("SELECT id, name FROM subjects ORDER BY name"))
    return [SubjectResponse(**dict(row)) for row in result.mappings().all()]


@router.post(
    "/owner/subjects",
    response_model=SubjectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_subject(
    data: SubjectCreateRequest,
    current_user: CurrentUser = Depends(require_role("org_owner")),
    session: AsyncSession = Depends(get_db),
):
    try:
        result = await session.execute(
            text(
                """
                INSERT INTO subjects (name)
                VALUES (:name)
                RETURNING id, name
            """
            ),
            {"name": data.name},
        )
        subject = result.mappings().one()
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A subject with this name already exists",
        )
    return SubjectResponse(**dict(subject))


@router.get("/tutors", response_model=list[TutorProfileResponse])
async def list_tutors(
    search: str | None = Query(default=None, max_length=100),
    subject_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    normalized_search = search.strip() if search and search.strip() else None
    result = await session.execute(
        text(
            f"""
            SELECT {PROFILE_COLUMNS}
            {PROFILE_FROM}
            WHERE t.status = 'active'
              AND t.is_published = TRUE
              AND (
                    CAST(:search_pattern AS TEXT) IS NULL
                    OR u.full_name ILIKE :search_pattern
                    OR t.headline ILIKE :search_pattern
                    OR t.bio ILIKE :search_pattern
              )
              AND (
                    CAST(:subject_id AS INTEGER) IS NULL
                    OR EXISTS (
                        SELECT 1
                        FROM tutor_subjects AS subject_match
                        WHERE subject_match.tutor_id = t.id
                          AND subject_match.subject_id = :subject_id
                    )
              )
            GROUP BY t.id, u.full_name
            ORDER BY t.rating_avg DESC NULLS LAST,
                     t.rating_count DESC,
                     u.full_name
            LIMIT :limit OFFSET :offset
        """
        ),
        {
            "search_pattern": f"%{normalized_search}%" if normalized_search else None,
            "subject_id": subject_id,
            "limit": limit,
            "offset": offset,
        },
    )
    return [TutorProfileResponse(**dict(row)) for row in result.mappings().all()]


@router.get("/tutors/me", response_model=MyTutorProfileResponse)
async def get_my_tutor_profile(
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text(
            f"""
            SELECT {PROFILE_COLUMNS},
                   t.status AS tutor_status,
                   t.is_published
            {PROFILE_FROM}
            WHERE t.user_id = :user_id
            GROUP BY t.id, u.full_name
        """
        ),
        {"user_id": current_user.id},
    )
    profile = result.mappings().one_or_none()
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tutor profile not found",
        )
    return MyTutorProfileResponse(**dict(profile))


@router.patch("/tutors/me", response_model=MyTutorProfileResponse)
async def update_my_tutor_profile(
    data: TutorProfileUpdateRequest,
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    tutor = (
        (
            await session.execute(
                text(
                    """
                SELECT id, status
                FROM tutors
                WHERE user_id = :user_id
                FOR UPDATE
            """
                ),
                {"user_id": current_user.id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if tutor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tutor profile not found",
        )
    if tutor["status"] == "suspended":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your tutor account is suspended; profile changes are disabled",
        )
    if data.is_published is True and tutor["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only approved tutors can publish their profile",
        )

    updates = data.model_dump(exclude_unset=True)
    assignments = ", ".join(f"{field} = :{field}" for field in updates)
    await session.execute(
        text(
            f"""
            UPDATE tutors
            SET {assignments}
            WHERE id = :tutor_id
        """
        ),
        {**updates, "tutor_id": tutor["id"]},
    )
    await session.commit()
    return await get_my_tutor_profile(current_user=current_user, session=session)


@router.put("/tutors/me/subjects", response_model=list[SubjectResponse])
async def update_my_tutor_subjects(
    data: TutorSubjectsUpdateRequest,
    current_user: CurrentUser = Depends(require_role("tutor")),
    session: AsyncSession = Depends(get_db),
):
    tutor = (
        (
            await session.execute(
                text(
                    """
                SELECT id, status
                FROM tutors
                WHERE user_id = :user_id
                FOR UPDATE
            """
                ),
                {"user_id": current_user.id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if tutor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tutor profile not found",
        )
    if tutor["status"] == "suspended":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your tutor account is suspended; subject changes are disabled",
        )
    tutor_id = tutor["id"]

    if data.subject_ids:
        result = await session.execute(
            text("SELECT id FROM subjects WHERE id = ANY(:subject_ids)"),
            {"subject_ids": data.subject_ids},
        )
        known_ids = {row["id"] for row in result.mappings().all()}
        unknown_ids = sorted(set(data.subject_ids) - known_ids)
        if unknown_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"unknown_subject_ids": unknown_ids},
            )

    await session.execute(
        text("DELETE FROM tutor_subjects WHERE tutor_id = :tutor_id"),
        {"tutor_id": tutor_id},
    )
    if data.subject_ids:
        await session.execute(
            text(
                """
                INSERT INTO tutor_subjects (tutor_id, subject_id)
                SELECT :tutor_id, id
                FROM subjects
                WHERE id = ANY(:subject_ids)
            """
            ),
            {"tutor_id": tutor_id, "subject_ids": data.subject_ids},
        )
    await session.commit()

    result = await session.execute(
        text(
            """
            SELECT s.id, s.name
            FROM tutor_subjects AS ts
            JOIN subjects AS s ON s.id = ts.subject_id
            WHERE ts.tutor_id = :tutor_id
            ORDER BY s.name
        """
        ),
        {"tutor_id": tutor_id},
    )
    return [SubjectResponse(**dict(row)) for row in result.mappings().all()]


@router.get("/tutors/{tutor_id}", response_model=TutorProfileResponse)
async def get_tutor_profile(
    tutor_id: UUID,
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text(
            f"""
            SELECT {PROFILE_COLUMNS}
            {PROFILE_FROM}
            WHERE t.id = :tutor_id
              AND t.status = 'active'
              AND t.is_published = TRUE
            GROUP BY t.id, u.full_name
        """
        ),
        {"tutor_id": tutor_id},
    )
    profile = result.mappings().one_or_none()
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published tutor profile not found",
        )
    return TutorProfileResponse(**dict(profile))
