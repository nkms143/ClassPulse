"""Authentication routes (API-001, API-002, REQ-001)."""

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.core.exceptions import AppException
from app.core.rate_limit import login_rate_limiter
from app.models.user import User
from app.schemas.auth import AuthMeResponse, LoginRequest, LoginResponse
from app.services.auth_service import authenticate_user

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=LoginResponse, status_code=status.HTTP_200_OK)
async def login(
    request: Request,
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> LoginResponse:
    """Authenticate user via email/password and return signed JWT access token (REQ-001, API-001)."""
    client_ip = request.client.host if request.client else "unknown"
    limited, retry_after = login_rate_limiter.is_rate_limited(client_ip, payload.email)
    if limited:
        raise AppException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
            error_code="RATE_LIMIT_EXCEEDED",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        response = await authenticate_user(db, payload)
    except AppException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            login_rate_limiter.record_failure(client_ip, payload.email)
        raise

    login_rate_limiter.reset_email(payload.email)
    return response


@router.get("/me", response_model=AuthMeResponse, status_code=status.HTTP_200_OK)
async def get_me(
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> AuthMeResponse:
    """Return currently authenticated user profile and canonical role (REQ-001, API-002)."""
    return AuthMeResponse.model_validate(current_user)
