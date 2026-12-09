"""Authentication service (REQ-001)."""

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import User
from app.schemas.auth import AuthUserSummary, LoginRequest, LoginResponse

DUMMY_BCRYPT_HASH = hash_password("classpulse-constant-time-dummy-password")


async def authenticate_user(db: AsyncSession, payload: LoginRequest) -> LoginResponse:
    """Authenticate email/password and return signed JWT with canonical role claims."""
    normalized_email = payload.email.strip().lower()
    result = await db.execute(select(User).where(func.lower(User.email) == normalized_email))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        verify_password(payload.password, DUMMY_BCRYPT_HASH)
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            error_code="INVALID_CREDENTIALS",
        )

    if not verify_password(payload.password, user.password_hash):
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            error_code="INVALID_CREDENTIALS",
        )

    token, expires_in = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        token_version=getattr(user, "token_version", 1) or 1,
    )
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=AuthUserSummary.model_validate(user),
    )
