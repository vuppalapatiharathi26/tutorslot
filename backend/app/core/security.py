import hashlib
from datetime import datetime, timedelta,timezone
import jwt
from jwt import InvalidTokenError
from passlib.context import CryptContext
from app.core.config import settings

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
def hash_password(plain: str) -> str:
    return _pwd.hash(plain)
def verify_password(plain: str, hashed: str) -> bool:
    return _pwd.verify(plain, hashed)
def hash_token(token: str) -> str:
    """Refresh and reset tokens are stored only as SHA-256 hashes."""
    return hashlib.sha256(token.encode()).hexdigest()

def create_access_token(user_id: str, role :str) -> str:
    """Create a JWT access token with a 15 minute expiration."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_MINUTES
                               ),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM,
                      )

def decode_access_token(token: str) -> dict | None:
    """Verify a JWT and return its claims, or None if invalid."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            options = {"require": ["sub","role","exp"],
                       }


        )
        if not isinstance(payload.get("sub"),str):
            return None
        if not isinstance(payload.get("role"),str):
            return None
        return payload
    except InvalidTokenError:
        return None