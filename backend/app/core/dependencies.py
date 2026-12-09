"""Authentication and RBAC FastAPI dependencies."""

from collections.abc import Callable
from uuid import UUID

import jwt
from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.security import decode_access_token
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Validate Bearer JWT, verify user existence/active status/role match in DB (REQ-001, EDGE-010)."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication token.",
            error_code="UNAUTHORIZED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = UUID(str(payload["user_id"]))
        sub_id = UUID(str(payload["sub"]))
        token_role = str(payload["role"])
        raw_tv = payload.get("token_version", 1)
        if isinstance(raw_tv, bool) or not isinstance(raw_tv, int):
            raise ValueError("Invalid token_version claim")
        token_version = raw_tv
    except (jwt.PyJWTError, ValueError, KeyError):
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            error_code="UNAUTHORIZED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user_id != sub_id:
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token subject.",
            error_code="UNAUTHORIZED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    user_token_version = getattr(user, "token_version", 1)
    if user_token_version is None:
        user_token_version = 1

    if user is None or not user.is_active or user.role != token_role or user_token_version != token_version:
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User session is invalid or deactivated.",
            error_code="UNAUTHORIZED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Detach read-only user and close implicit read transaction so route services can use
    # top-level `async with db.begin():` cleanly.
    db.expunge(user)
    await db.rollback()
    return user


def require_roles(*allowed_roles: str) -> Callable[[User], User]:
    """Enforce RBAC role membership on protected endpoints."""

    async def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
                error_code="FORBIDDEN",
            )
        return current_user

    return role_checker
