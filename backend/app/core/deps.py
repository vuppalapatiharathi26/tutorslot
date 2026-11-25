 
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from uuid import UUID
 
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
 
from app.core.security import decode_access_token
from app.db.session import AsyncSessionLocal
 
 
# Read Bearer tokens from the Authorization header
bearer_scheme = HTTPBearer(auto_error=False)
 
 
@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    email: str
    full_name: str
    role: str
    is_active: bool
    timezone: str
 
 
# Database session dependency
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
 
 
# Authenticate the current user
async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db),
) -> CurrentUser:
 
    # Check whether the Authorization header exists
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
 
    # Decode and verify JWT
    payload = decode_access_token(credentials.credentials)
 
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
 
    # Validate the user ID from the token
    try:
        user_id = UUID(payload["sub"])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
 
    # Load the latest user information from PostgreSQL
    result = await session.execute(
        text("""
            SELECT id, email, full_name, role, is_active, timezone
            FROM users
            WHERE id = :user_id
        """),
        {"user_id": user_id},
    )
 
    user = result.mappings().one_or_none()
 
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )
 
    # Block suspended or inactive users
    if not user["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is suspended or inactive",
        )
 
    return CurrentUser(
        id=user["id"],
        email=user["email"],
        full_name=user["full_name"],
        role=user["role"],
        is_active=user["is_active"],
        timezone=user["timezone"],
    )
 
 
# Role-based authorization
def require_role(*allowed_roles: str):
 
    async def role_checker(
        current_user: CurrentUser = Depends(get_current_user),
    ) -> CurrentUser:
 
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this resource",
            )
 
        return current_user
 
    return role_checker
