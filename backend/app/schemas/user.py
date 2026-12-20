"""User management schemas (API-003, API-004, API-005)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import EMAIL_REGEX, NON_WHITESPACE_REGEX, RoleType, strip_if_str


class UserListItem(BaseModel):
    """User summary row."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: str
    role: RoleType
    allow_multiple_classes: bool = False
    can_collect_fees: bool = False
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @field_validator("allow_multiple_classes", "can_collect_fees", mode="before")
    @classmethod
    def _default_false_if_none(cls, v: object) -> object:
        return False if v is None else v


class UserListResponse(BaseModel):
    """GET /api/v1/users paginated response."""

    items: list[UserListItem]
    total: int
    page: int
    page_size: int


class UserCreateRequest(BaseModel):
    """POST /api/v1/users payload."""

    full_name: str = Field(min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX)
    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)
    password: str = Field(min_length=8, max_length=128)
    role: RoleType
    allow_multiple_classes: bool = False
    can_collect_fees: bool = False

    @field_validator("full_name", "email", mode="before")
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("password")
    @classmethod
    def _reject_whitespace_password(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Password cannot be whitespace-only.")
        return v


class UserCreateResponse(BaseModel):
    """POST /api/v1/users response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: str
    role: RoleType
    allow_multiple_classes: bool = False
    can_collect_fees: bool = False
    is_active: bool
    created_by: UUID | None
    updated_by: UUID | None
    created_at: datetime
    updated_at: datetime

    @field_validator("allow_multiple_classes", "can_collect_fees", mode="before")
    @classmethod
    def _default_false_if_none(cls, v: object) -> object:
        return False if v is None else v


class UserUpdateRequest(BaseModel):
    """PATCH /api/v1/users/{user_id} payload."""

    full_name: str | None = Field(
        default=None, min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX
    )
    role: RoleType | None = None
    allow_multiple_classes: bool | None = None
    can_collect_fees: bool | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)

    @field_validator("full_name", mode="before")
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("password")
    @classmethod
    def _reject_whitespace_password(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("Password cannot be whitespace-only.")
        return v


class UserUpdateResponse(BaseModel):
    """PATCH /api/v1/users/{user_id} response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: str
    role: RoleType
    allow_multiple_classes: bool = False
    can_collect_fees: bool = False
    is_active: bool
    updated_by: UUID | None
    updated_at: datetime

    @field_validator("allow_multiple_classes", "can_collect_fees", mode="before")
    @classmethod
    def _default_false_if_none(cls, v: object) -> object:
        return False if v is None else v
