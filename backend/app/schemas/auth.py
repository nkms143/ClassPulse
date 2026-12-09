"""Authentication schemas (API-001, API-002)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import EMAIL_REGEX, RoleType


class LoginRequest(BaseModel):
    """POST /api/v1/auth/login payload."""

    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)
    password: str = Field(min_length=1, max_length=128)


class AuthUserSummary(BaseModel):
    """Embedded user profile returned on login."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: str
    role: RoleType
    is_active: bool


class LoginResponse(BaseModel):
    """POST /api/v1/auth/login response."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: AuthUserSummary


class AuthMeResponse(BaseModel):
    """GET /api/v1/auth/me response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: str
    role: RoleType
    is_active: bool
    created_at: datetime
    updated_at: datetime
