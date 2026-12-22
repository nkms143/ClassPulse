"""Schemas for student fee history, non-billing months, and academic year rollover (API-050..API-054)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import (
    ACADEMIC_YEAR_REGEX,
    FEE_MONTH_REGEX,
    NON_WHITESPACE_REGEX,
    MoneyDecimal,
    strip_if_str,
)

RolloverActionType = Literal["promote", "retain", "graduate", "dropout"]


class StudentFeeHistoryItem(BaseModel):
    """Single effective-dated fee rate entry (API-050)."""

    id: UUID
    student_id: UUID
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    monthly_fee_amount: MoneyDecimal
    effective_from: date
    effective_to: date | None
    reason: str | None
    created_by: UUID
    created_at: datetime


class StudentFeeHistoryResponse(BaseModel):
    """GET /api/v1/students/{student_id}/fee-history response (API-050)."""

    student_id: UUID
    items: list[StudentFeeHistoryItem]


class NonBillingMonthItem(BaseModel):
    """Single non-billing month row (API-051)."""

    id: UUID
    batch_id: UUID | None
    batch_name: str | None
    academic_year: str
    fee_month: str
    created_by: UUID
    created_at: datetime


class NonBillingMonthsListResponse(BaseModel):
    """GET /api/v1/settings/non-billing-months response (API-051)."""

    items: list[NonBillingMonthItem]


class NonBillingMonthsReplaceRequest(BaseModel):
    """PUT /api/v1/settings/non-billing-months payload (API-052)."""

    academic_year: str = Field(pattern=ACADEMIC_YEAR_REGEX)
    batch_id: UUID | None = None
    fee_months: list[str]

    @field_validator("fee_months")
    @classmethod
    def validate_fee_months(cls, v: list[str]) -> list[str]:
        import re

        pattern = re.compile(FEE_MONTH_REGEX)
        seen: set[str] = set()
        out: list[str] = []
        for m in v:
            cleaned = m.strip()
            if not pattern.fullmatch(cleaned):
                raise ValueError(f"Invalid fee_month '{m}'; expected YYYY-MM")
            if cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
        return out


class NonBillingMonthsReplaceResponse(BaseModel):
    """PUT /api/v1/settings/non-billing-months response (API-052)."""

    academic_year: str
    batch_id: UUID | None
    fee_months: list[str]
    updated_count: int


class RolloverBatchMapping(BaseModel):
    """Batch transition mapping for rollover preview/execute."""

    from_batch_id: UUID
    to_batch_id: UUID | None = None
    new_batch_name: str | None = Field(default=None, max_length=120)
    new_default_monthly_fee: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    archive_source_batch: bool = False


class RolloverStudentAction(BaseModel):
    """Per-student rollover action."""

    student_id: UUID
    action: RolloverActionType
    to_batch_id: UUID | None = None
    new_monthly_fee_amount: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    reason: str | None = Field(default=None, max_length=255)


class RolloverPreviewRequest(BaseModel):
    """POST /api/v1/rollover/preview payload (API-053)."""

    from_academic_year: str = Field(pattern=ACADEMIC_YEAR_REGEX)
    to_academic_year: str = Field(pattern=ACADEMIC_YEAR_REGEX)
    first_billable_month: str = Field(pattern=FEE_MONTH_REGEX)
    pro_rata_amount: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    batch_mappings: list[RolloverBatchMapping]
    student_actions: list[RolloverStudentAction]

    @model_validator(mode="after")
    def validate_unique_student_actions(self) -> "RolloverPreviewRequest":
        seen: set[UUID] = set()
        for item in self.student_actions:
            if item.student_id in seen:
                raise ValueError(f"Duplicate student_id in student_actions: {item.student_id}")
            seen.add(item.student_id)
        return self


class RolloverSummary(BaseModel):
    """Dry-run summary counts."""

    promote_count: int
    retain_count: int
    graduate_count: int
    dropout_count: int
    total_students: int


class RolloverFeeChangeItem(BaseModel):
    """Fee change preview row."""

    student_id: UUID
    student_code: str
    full_name: str
    from_fee: MoneyDecimal
    to_fee: MoneyDecimal | None
    action: RolloverActionType


class RolloverCarriedBalanceItem(BaseModel):
    """Carried unpaid prior balance item."""

    student_id: UUID
    student_code: str
    full_name: str
    unpaid_amount: MoneyDecimal
    overdue_months: list[str]


class RolloverBatchArchiveItem(BaseModel):
    """Batch scheduled for archiving."""

    batch_id: UUID
    batch_name: str


class RolloverPreviewResponse(BaseModel):
    """POST /api/v1/rollover/preview response (API-053)."""

    from_academic_year: str
    to_academic_year: str
    first_billable_month: str
    summary: RolloverSummary
    fee_changes: list[RolloverFeeChangeItem]
    carried_unpaid_balances: list[RolloverCarriedBalanceItem]
    batches_to_archive: list[RolloverBatchArchiveItem]


class RolloverExecuteRequest(RolloverPreviewRequest):
    """POST /api/v1/rollover/execute payload (API-054)."""

    idempotency_key: str = Field(min_length=8, max_length=64, pattern=NON_WHITESPACE_REGEX)
    copy_teachers: bool = False

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def _strip_key(cls, v: object) -> object:
        return strip_if_str(v)


class RolloverRunInfo(BaseModel):
    """Rollover run metadata returned by API-054."""

    id: UUID
    institute_id: UUID
    from_academic_year: str
    to_academic_year: str
    idempotency_key: str
    status: Literal["completed", "running", "failed"]
    created_by: UUID
    created_at: datetime
    completed_at: datetime | None


class RolloverPromotionSummary(BaseModel):
    """Promotion counts returned by API-054."""

    promote_count: int
    retain_count: int
    graduate_count: int
    dropout_count: int
    total_processed: int


class RolloverExecuteResponse(BaseModel):
    """POST /api/v1/rollover/execute response (API-054)."""

    run: RolloverRunInfo
    promotion_summary: RolloverPromotionSummary
