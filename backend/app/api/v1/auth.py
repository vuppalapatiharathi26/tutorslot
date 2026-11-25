 
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
 
from app.core.deps import get_db
from app.core.security import hash_password
from app.schemas.auth import RegisterRequest, UserResponse
 
router = APIRouter(prefix="/auth", tags=["Authentication"])
 
 
@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_student(
    data: RegisterRequest,
    session: AsyncSession = Depends(get_db),
):
    email = data.email.strip().lower()
 
    # Check whether the email already exists
    existing_user = await session.execute(
        text("""
            SELECT id
            FROM users
            WHERE lower(email) = :email
        """),
        {"email": email},
    )
 
    if existing_user.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )
 
    # Hash the password before storing it
    password_hash = hash_password(data.password)
 
    try:
        result = await session.execute(
            text("""
                INSERT INTO users (email, 
                password_hash,
                full_name,
                role,
                timezone)
                VALUES (:email, :password_hash, :full_name, 'student', :timezone)
                RETURNING id, email,full_name, role, timezone, is_active, created_at
            """),
            {"email": email, "password_hash": password_hash, "full_name": data.full_name.strip(), "timezone": data.timezone},
        )
        new_user = result.mappings().one()
        await session.commit()
        return UserResponse(**dict(new_user))
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists",
    )