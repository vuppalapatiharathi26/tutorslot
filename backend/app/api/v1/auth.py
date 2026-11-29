 
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user, get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.schemas.auth import (
    LoginRequest,
    ProfileResponse,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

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


@router.post("/login", response_model=TokenResponse)
async def login(
    data: LoginRequest,
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        text("""
            SELECT id, email, password_hash, role
            FROM users
            WHERE lower(email) = :email AND is_active = TRUE
        """),
        {"email": data.email},
    )
    user = result.mappings().one_or_none()

    if user is None or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return TokenResponse(
        access_token=create_access_token(str(user["id"]), user["role"]),
        expires_in=settings.ACCESS_TOKEN_MINUTES * 60,
    )


@router.get("/me", response_model=ProfileResponse)
async def get_profile(current_user: CurrentUser = Depends(get_current_user)):
    return ProfileResponse(
        id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
        role=current_user.role,
        timezone=current_user.timezone,
        is_active=current_user.is_active,
    )