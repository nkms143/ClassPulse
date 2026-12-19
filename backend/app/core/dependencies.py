"""Authentication and RBAC FastAPI dependencies."""

from collections.abc import Awaitable, Callable
from uuid import UUID

import jwt
from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.security import decode_access_token
from app.core.utils import now_ist
from app.models.institute import Institute
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


def validate_institute_access(institute: Institute | None) -> None:
    """Enforce SaaS subscription and trial lifecycle lockout (REQ-021, EDGE-022)."""
    if institute is None or not institute.is_active or institute.plan_status == "Suspended":
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your institute account is currently suspended or inactive. Please contact support.",
            error_code="INSTITUTE_SUSPENDED",
        )
    if (
        institute.plan_status == "Trial"
        and institute.trial_ends_at is not None
        and institute.trial_ends_at < now_ist()
    ):
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your 14-day free trial has expired. Please contact support to activate your subscription.",
            error_code="TRIAL_EXPIRED",
        )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Validate Bearer JWT, verify user/institute status & claims in DB (REQ-001, REQ-017, REQ-021)."""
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
        raw_inst = payload.get("institute_id")
        token_institute_id = UUID(str(raw_inst)) if raw_inst is not None else None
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

    result = await db.execute(
        select(User, Institute)
        .outerjoin(Institute, Institute.id == User.institute_id)
        .where(User.id == user_id)
    )
    if isinstance(result, Result):
        row = result.first()
        user = row[0] if row is not None else None
        institute = row[1] if row is not None else None
        has_joined_institute = True
    else:
        # Compatibility fallback for unit-test mock results that only implement scalar_one_or_none().
        user = result.scalar_one_or_none()
        institute = None
        has_joined_institute = False

    user_token_version = getattr(user, "token_version", 1)
    if user_token_version is None:
        user_token_version = 1

    if (
        user is None
        or not user.is_active
        or user.role != token_role
        or user.institute_id != token_institute_id
        or user_token_version != token_version
    ):
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User session is invalid or deactivated.",
            error_code="UNAUTHORIZED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.role in ("admin", "operator", "viewer"):
        if not has_joined_institute:
            inst_result = await db.execute(
                select(Institute).where(Institute.id == user.institute_id)
            )
            institute = inst_result.scalar_one_or_none()
        validate_institute_access(institute)

    # Tag request.state for structured per-tenant request logging (never log tokens/PII)
    request.state.auth_user_id = str(user.id)
    request.state.auth_role = user.role
    request.state.auth_institute_id = (
        str(user.institute_id) if user.institute_id is not None else "super_admin"
    )

    # Detach read-only user and close implicit read transaction so route services can use
    # top-level `async with db.begin():` cleanly.
    db.expunge(user)
    await db.rollback()
    return user


def require_roles(*allowed_roles: str) -> Callable[[User], Awaitable[User]]:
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
