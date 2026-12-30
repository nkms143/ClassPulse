"""Authentication, Flow B self-service registration, and password reset schemas (API-001, API-002, API-033, API-034, API-040, API-041)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import (
    EMAIL_REGEX,
    INSTITUTE_PHONE_REGEX,
    NON_WHITESPACE_REGEX,
    UPI_ID_REGEX,
    CanonicalRoleType,
    InstituteType,
    PlanStatusType,
    strip_if_str,
)


class LoginRequest(BaseModel):
    """POST /api/v1/auth/login payload."""

    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)
    password: str = Field(min_length=1, max_length=128)


class AuthUserSummary(BaseModel):
    """Embedded user profile returned on login and registration."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: str
    role: CanonicalRoleType
    institute_id: UUID | None
    institute_type: InstituteType | None = None
    allow_multiple_classes: bool = False
    can_collect_fees: bool = False
    is_active: bool

    @field_validator("allow_multiple_classes", "can_collect_fees", mode="before")
    @classmethod
    def _default_false_if_none(cls, v: object) -> object:
        return False if v is None else v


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
    role: CanonicalRoleType
    institute_id: UUID | None
    institute_name: str | None = None
    institute_type: InstituteType | None = None
    allow_multiple_classes: bool = False
    can_collect_fees: bool = False
    plan_status: PlanStatusType | None = None
    trial_ends_at: datetime | None = None
    is_active: bool
    whatsapp_automation_enabled: bool = False
    whatsapp_operator_receipt_window_days: int | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("allow_multiple_classes", "can_collect_fees", mode="before")
    @classmethod
    def _default_false_if_none(cls, v: object) -> object:
        return False if v is None else v


class RegisterInstituteSendOtpRequest(BaseModel):
    """POST /api/v1/auth/register-institute/send-otp payload (API-033)."""

    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v


class RegisterInstituteSendOtpResponse(BaseModel):
    """POST /api/v1/auth/register-institute/send-otp response (API-033)."""

    message: str
    email: str
    expires_in_seconds: int = 600
    cooldown_seconds: int = 60


class RegisterInstituteVerifyRequest(BaseModel):
    """POST /api/v1/auth/register-institute/verify payload (API-034)."""

    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)
    otp: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")
    institute_name: str = Field(min_length=2, max_length=150, pattern=NON_WHITESPACE_REGEX)
    address: str = Field(min_length=2, max_length=500, pattern=NON_WHITESPACE_REGEX)
    phone: str = Field(min_length=7, max_length=20, pattern=INSTITUTE_PHONE_REGEX)
    upi_id: str = Field(min_length=3, max_length=120, pattern=UPI_ID_REGEX)
    full_name: str = Field(min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX)
    password: str = Field(min_length=8, max_length=128)

    @field_validator(
        "email", "otp", "institute_name", "address", "phone", "upi_id", "full_name", mode="before"
    )
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)


class RegisterInstituteSummary(BaseModel):
    """Embedded institute summary returned by Flow B verification (API-034)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institute_name: str
    plan_status: PlanStatusType
    trial_ends_at: datetime | None
    is_active: bool


class RegisterInstituteVerifyResponse(BaseModel):
    """POST /api/v1/auth/register-institute/verify response (API-034)."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    institute: RegisterInstituteSummary
    user: AuthUserSummary


class ForgotPasswordSendOtpRequest(BaseModel):
    """POST /api/v1/auth/forgot-password/send-otp payload (API-040)."""

    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v


class ForgotPasswordSendOtpResponse(BaseModel):
    """POST /api/v1/auth/forgot-password/send-otp response (API-040)."""

    message: str


class ForgotPasswordResetRequest(BaseModel):
    """POST /api/v1/auth/forgot-password/reset payload (API-041)."""

    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)
    otp: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("otp", mode="before")
    @classmethod
    def _strip_otp(cls, v: object) -> object:
        return strip_if_str(v)


class ForgotPasswordResetResponse(BaseModel):
    """POST /api/v1/auth/forgot-password/reset response (API-041)."""

    message: str
