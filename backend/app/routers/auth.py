"""Authentication routes (API-001, API-002, REQ-001)."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.auth import AuthMeResponse, LoginRequest, LoginResponse
from app.services.auth_service import authenticate_user

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=LoginResponse, status_code=status.HTTP_200_OK)
async def login(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> LoginResponse:
    """Authenticate user via email/password and return signed JWT access token (REQ-001, API-001)."""
    return await authenticate_user(db, payload)


@router.get("/me", response_model=AuthMeResponse, status_code=status.HTTP_200_OK)
async def get_me(
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> AuthMeResponse:
    """Return currently authenticated user profile and canonical role (REQ-001, API-002)."""
    return AuthMeResponse.model_validate(current_user)
