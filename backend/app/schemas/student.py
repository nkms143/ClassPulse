"""Student schemas (API-011, API-012, API-013, API-014)."""

import re
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.core.utils import MIN_OPERATIONAL_DATE, normalize_indian_phone, today_ist
from app.schemas.common import (
    NON_WHITESPACE_REGEX,
    MoneyDecimal,
    StudentStatusType,
    strip_if_str,
)

STRICT_DATE_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")


class StudentListItem(BaseModel):
    """Student directory row (API-011)."""

    id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    enrollment_date: date
    status: StudentStatusType
    created_at: datetime
    updated_at: datetime


class StudentListResponse(BaseModel):
    """GET /api/v1/students paginated response."""

    items: list[StudentListItem]
    total: int
    page: int
    page_size: int


class StudentDetailResponse(BaseModel):
    """GET /api/v1/students/{student_id} response (API-012)."""

    id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    enrollment_date: date
    status: StudentStatusType
    created_by: UUID
    updated_by: UUID
    created_at: datetime
    updated_at: datetime


class StudentCreateRequest(BaseModel):
    """POST /api/v1/students payload (API-013)."""

    full_name: str = Field(min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX)
    parent_name: str = Field(min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX)
    parent_whatsapp: str = Field(min_length=10, max_length=20)
    batch_id: UUID
    monthly_fee_amount: Decimal | None = Field(default=None, gt=0, le=1000000, decimal_places=2)
    billing_cycle_day: int = Field(ge=1, le=31)
    enrollment_date: date
    status: StudentStatusType = "Active"

    @field_validator("full_name", "parent_name", mode="before")
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("parent_whatsapp")
    @classmethod
    def validate_and_normalize_phone(cls, v: str) -> str:
        return normalize_indian_phone(v)

    @field_validator("enrollment_date", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("enrollment_date must follow YYYY-MM-DD format")
        return v

    @field_validator("enrollment_date")
    @classmethod
    def validate_enrollment_bounds(cls, v: date) -> date:
        if v < MIN_OPERATIONAL_DATE or v > today_ist():
            raise ValueError(
                f"enrollment_date must be between {MIN_OPERATIONAL_DATE.isoformat()} and today"
            )
        return v


class StudentCreateResponse(BaseModel):
    """POST /api/v1/students response (API-013)."""

    id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    enrollment_date: date
    status: StudentStatusType
    created_by: UUID
    updated_by: UUID
    created_at: datetime
    updated_at: datetime


class StudentUpdateRequest(BaseModel):
    """PATCH /api/v1/students/{student_id} payload (API-014)."""

    full_name: str | None = Field(
        default=None, min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX
    )
    parent_name: str | None = Field(
        default=None, min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX
    )
    parent_whatsapp: str | None = Field(default=None, min_length=10, max_length=20)
    batch_id: UUID | None = None
    monthly_fee_amount: Decimal | None = Field(default=None, gt=0, le=1000000, decimal_places=2)
    billing_cycle_day: int | None = Field(default=None, ge=1, le=31)
    enrollment_date: date | None = None
    status: StudentStatusType | None = None

    @field_validator("full_name", "parent_name", mode="before")
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("parent_whatsapp")
    @classmethod
    def validate_and_normalize_phone(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return normalize_indian_phone(v)

    @field_validator("enrollment_date", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("enrollment_date must follow YYYY-MM-DD format")
        return v

    @field_validator("enrollment_date")
    @classmethod
    def validate_enrollment_bounds(cls, v: date | None) -> date | None:
        if v is not None and (v < MIN_OPERATIONAL_DATE or v > today_ist()):
            raise ValueError(
                f"enrollment_date must be between {MIN_OPERATIONAL_DATE.isoformat()} and today"
            )
        return v


class StudentUpdateResponse(BaseModel):
    """PATCH /api/v1/students/{student_id} response (API-014)."""

    id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    enrollment_date: date
    status: StudentStatusType
    updated_by: UUID
    updated_at: datetime
