"""Batch schemas (API-008, API-009, API-010)."""

import re
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import NON_WHITESPACE_REGEX, MoneyDecimal, strip_if_str

ACADEMIC_YEAR_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}$")


def _validate_academic_year(v: object) -> str | None:
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValueError("academic_year must be a string in YYYY-YY format.")
    cleaned = v.strip()
    if not cleaned:
        return None
    if not ACADEMIC_YEAR_PATTERN.match(cleaned):
        raise ValueError("academic_year must be in YYYY-YY format.")
    start_year = int(cleaned[:4])
    end_yy = int(cleaned[5:7])
    if end_yy != (start_year + 1) % 100:
        raise ValueError("academic_year must be consecutive (e.g. 2026-27).")
    return cleaned


class BatchListItem(BaseModel):
    """Batch list row including active student count."""

    id: UUID
    batch_name: str
    schedule_description: str | None
    academic_year: str | None = None
    batch_academic_year: str | None = None
    default_monthly_fee: MoneyDecimal
    is_active: bool
    active_student_count: int
    created_at: datetime
    updated_at: datetime


class TeacherBatchItem(BaseModel):
    """Teacher batch projection omitting default_monthly_fee completely (API-008)."""

    id: UUID
    batch_name: str
    schedule_description: str | None
    academic_year: str | None = None
    batch_academic_year: str | None = None
    is_active: bool
    active_student_count: int
    created_at: datetime
    updated_at: datetime


class TeacherBatchListResponse(BaseModel):
    """GET /api/v1/batches response for role='teacher'."""

    items: list[TeacherBatchItem]
    total: int


class BatchListResponse(BaseModel):
    """GET /api/v1/batches response."""

    items: list[BatchListItem]
    total: int


class BatchCreateRequest(BaseModel):
    """POST /api/v1/batches payload."""

    batch_name: str = Field(min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX)
    schedule_description: str | None = Field(default=None, max_length=255)
    default_monthly_fee: Decimal = Field(ge=0, le=1000000, decimal_places=2)
    academic_year: str | None = Field(default=None, max_length=7)

    @field_validator("batch_name", mode="before")
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("academic_year", mode="before")
    @classmethod
    def _check_academic_year(cls, v: object) -> str | None:
        return _validate_academic_year(v)


class BatchCreateResponse(BaseModel):
    """POST /api/v1/batches response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    batch_name: str
    schedule_description: str | None
    default_monthly_fee: MoneyDecimal
    academic_year: str | None = None
    is_active: bool
    created_by: UUID
    updated_by: UUID
    created_at: datetime
    updated_at: datetime


class BatchUpdateRequest(BaseModel):
    """PATCH /api/v1/batches/{batch_id} payload."""

    batch_name: str | None = Field(
        default=None, min_length=2, max_length=120, pattern=NON_WHITESPACE_REGEX
    )
    schedule_description: str | None = Field(default=None, max_length=255)
    default_monthly_fee: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    academic_year: str | None = Field(default=None, max_length=7)
    is_active: bool | None = None

    @field_validator("batch_name", mode="before")
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("academic_year", mode="before")
    @classmethod
    def _check_academic_year(cls, v: object) -> str | None:
        return _validate_academic_year(v)


class BatchUpdateResponse(BaseModel):
    """PATCH /api/v1/batches/{batch_id} response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    batch_name: str
    schedule_description: str | None
    default_monthly_fee: MoneyDecimal
    academic_year: str | None = None
    is_active: bool
    updated_by: UUID
    updated_at: datetime
