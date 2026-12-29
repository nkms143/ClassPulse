"""Super Admin schemas for Flow A provisioning and institute lifecycle management (API-035 to API-038)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.auth import AuthUserSummary
from app.schemas.common import (
    EMAIL_REGEX,
    INSTITUTE_PHONE_REGEX,
    NON_WHITESPACE_REGEX,
    UPI_ID_REGEX,
    PlanStatusType,
    strip_if_str,
)


class SuperAdminInstituteItem(BaseModel):
    """Privacy-safe institute summary with aggregated counts only (API-035)."""

    id: UUID
    institute_name: str
    phone: str
    whatsapp_contact_url: str
    plan_status: PlanStatusType
    trial_ends_at: datetime | None
    is_active: bool
    institute_type: Literal["tuition", "school"]
    active_student_count: int
    staff_user_count: int
    total_receipt_count: int
    created_at: datetime
    updated_at: datetime


class SuperAdminInstituteListResponse(BaseModel):
    """GET /api/v1/super-admin/institutes paginated response (API-035)."""

    items: list[SuperAdminInstituteItem]
    total: int
    page: int
    page_size: int


class SuperAdminCreateInstituteRequest(BaseModel):
    """POST /api/v1/super-admin/institutes payload (API-036 Flow A)."""

    institute_name: str = Field(min_length=2, max_length=150, pattern=NON_WHITESPACE_REGEX)
    address: str = Field(min_length=2, max_length=500, pattern=NON_WHITESPACE_REGEX)
    phone: str = Field(min_length=7, max_length=20, pattern=INSTITUTE_PHONE_REGEX)
    upi_id: str = Field(min_length=3, max_length=120, pattern=UPI_ID_REGEX)
    plan_status: Literal["Active", "Trial"]
    trial_days: int = Field(default=14, ge=1, le=365)
    admin_full_name: str = Field(min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX)
    admin_email: str = Field(min_length=5, max_length=255, pattern=EMAIL_REGEX)
    admin_password: str = Field(min_length=8, max_length=128)

    @field_validator(
        "institute_name",
        "address",
        "phone",
        "upi_id",
        "admin_full_name",
        "admin_email",
        mode="before",
    )
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)


class SuperAdminProvisionedInstitute(BaseModel):
    """Provisioned institute details returned by Flow A (API-036)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institute_name: str
    address: str
    phone: str
    upi_id: str
    plan_status: PlanStatusType
    trial_ends_at: datetime | None
    is_active: bool
    created_at: datetime


class SuperAdminCreateInstituteResponse(BaseModel):
    """POST /api/v1/super-admin/institutes response (API-036)."""

    institute: SuperAdminProvisionedInstitute
    admin_user: AuthUserSummary


class SuperAdminInstituteStatusRequest(BaseModel):
    """PATCH /api/v1/super-admin/institutes/{institute_id}/status payload (API-037)."""

    plan_status: PlanStatusType
    is_active: bool
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, v: object) -> object:
        return strip_if_str(v)


class SuperAdminInstituteStatusResponse(BaseModel):
    """PATCH /api/v1/super-admin/institutes/{institute_id}/status response (API-037)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institute_name: str
    plan_status: PlanStatusType
    trial_ends_at: datetime | None
    is_active: bool
    updated_by: UUID | None
    updated_at: datetime


class SuperAdminExtendTrialRequest(BaseModel):
    """PATCH /api/v1/super-admin/institutes/{institute_id}/extend-trial payload (API-038)."""

    extend_days: int = Field(ge=1, le=365)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, v: object) -> object:
        return strip_if_str(v)


class SuperAdminExtendTrialResponse(BaseModel):
    """PATCH /api/v1/super-admin/institutes/{institute_id}/extend-trial response (API-038)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institute_name: str
    plan_status: PlanStatusType
    trial_ends_at: datetime
    is_active: bool
    updated_by: UUID | None
    updated_at: datetime
