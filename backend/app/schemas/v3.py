"""Pydantic v2 schemas for ClassPulse v3.0.0 (API-055..API-068)."""

import re
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import (
    NON_WHITESPACE_REGEX,
    InstituteType,
    MoneyDecimal,
    StudentStatusType,
    strip_if_str,
)

FIRST_OF_MONTH_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-01$")
STRICT_DATE_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")


# ---------------------------------------------------------------------------
# API-055: Institute Type Toggle
# ---------------------------------------------------------------------------


class InstituteTypeUpdateRequest(BaseModel):
    """PATCH /api/v1/super-admin/institutes/{institute_id}/type payload (API-055)."""

    institute_type: InstituteType


class InstituteTypeUpdateResponse(BaseModel):
    """PATCH /api/v1/super-admin/institutes/{institute_id}/type response (API-055)."""

    id: UUID
    institute_name: str
    institute_type: InstituteType
    updated_by: UUID | None
    updated_at: datetime


# ---------------------------------------------------------------------------
# API-056..API-058: Fee Heads
# ---------------------------------------------------------------------------


class FeeHeadListItem(BaseModel):
    """Fee head summary item (API-056)."""

    id: UUID
    head_name: str
    default_amount: MoneyDecimal
    is_monthly: bool
    is_system_default: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


class FeeHeadListResponse(BaseModel):
    """GET /api/v1/fee-heads response (API-056)."""

    items: list[FeeHeadListItem]


class FeeHeadCreateRequest(BaseModel):
    """POST /api/v1/fee-heads payload (API-057)."""

    head_name: str = Field(min_length=2, max_length=100, pattern=NON_WHITESPACE_REGEX)
    default_amount: Decimal = Field(gt=0, le=1000000, decimal_places=2)
    is_monthly: bool = True

    @field_validator("head_name", mode="before")
    @classmethod
    def _strip_head_name(cls, v: object) -> object:
        return strip_if_str(v)


class FeeHeadCreateResponse(BaseModel):
    """POST /api/v1/fee-heads response (API-057)."""

    id: UUID
    head_name: str
    default_amount: MoneyDecimal
    is_monthly: bool
    is_system_default: bool
    is_active: bool
    created_by: UUID | None
    updated_by: UUID | None
    created_at: datetime
    updated_at: datetime


class FeeHeadUpdateRequest(BaseModel):
    """PATCH /api/v1/fee-heads/{fee_head_id} payload (API-058)."""

    head_name: str | None = Field(
        default=None, min_length=2, max_length=100, pattern=NON_WHITESPACE_REGEX
    )
    default_amount: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    is_active: bool | None = None

    @field_validator("head_name", mode="before")
    @classmethod
    def _strip_head_name(cls, v: object) -> object:
        return strip_if_str(v)


class FeeHeadUpdateResponse(BaseModel):
    """PATCH /api/v1/fee-heads/{fee_head_id} response (API-058)."""

    id: UUID
    head_name: str
    default_amount: MoneyDecimal
    is_monthly: bool
    is_system_default: bool
    is_active: bool
    updated_by: UUID | None
    updated_at: datetime


# ---------------------------------------------------------------------------
# API-059..API-061: Student Fee Overrides
# ---------------------------------------------------------------------------


class StudentFeeOverrideListItem(BaseModel):
    """Student fee override row (API-059)."""

    id: UUID
    student_id: UUID
    fee_head_id: UUID
    head_name: str
    is_enrolled: bool
    amount: MoneyDecimal
    effective_from: date
    created_by: UUID
    updated_by: UUID
    created_at: datetime
    updated_at: datetime


class StudentFeeOverrideListResponse(BaseModel):
    """GET /api/v1/student-fee-overrides response (API-059)."""

    items: list[StudentFeeOverrideListItem]


class StudentFeeOverrideCreateRequest(BaseModel):
    """POST /api/v1/student-fee-overrides payload (API-060)."""

    student_id: UUID
    fee_head_id: UUID
    is_enrolled: bool = True
    amount: Decimal | None = Field(default=None, gt=0, le=1000000, decimal_places=2)
    effective_from: date

    @field_validator("effective_from", mode="before")
    @classmethod
    def _validate_first_of_month(cls, v: object) -> object:
        if isinstance(v, str) and not FIRST_OF_MONTH_RE.fullmatch(v):
            raise ValueError("effective_from must be the 1st of a month (YYYY-MM-01)")
        if isinstance(v, date) and v.day != 1:
            raise ValueError("effective_from must be the 1st of a month")
        return v

    @field_validator("effective_from")
    @classmethod
    def _validate_day_is_one(cls, v: date) -> date:
        if v.day != 1:
            raise ValueError("effective_from must be the 1st of a month")
        return v


class StudentFeeOverrideCreateResponse(BaseModel):
    """POST /api/v1/student-fee-overrides response (API-060)."""

    id: UUID
    student_id: UUID
    fee_head_id: UUID
    is_enrolled: bool
    amount: MoneyDecimal
    effective_from: date
    created_by: UUID
    updated_by: UUID
    created_at: datetime
    updated_at: datetime


class StudentFeeOverrideUpdateRequest(BaseModel):
    """PATCH /api/v1/student-fee-overrides/{override_id} payload (API-061)."""

    is_enrolled: bool | None = None
    amount: Decimal | None = Field(default=None, gt=0, le=1000000, decimal_places=2)


class StudentFeeOverrideUpdateResponse(BaseModel):
    """PATCH /api/v1/student-fee-overrides/{override_id} response (API-061)."""

    id: UUID
    student_id: UUID
    fee_head_id: UUID
    is_enrolled: bool
    amount: MoneyDecimal
    effective_from: date
    updated_by: UUID
    updated_at: datetime


# ---------------------------------------------------------------------------
# API-062..API-065: Teacher Assignments & Fee Head Permissions
# ---------------------------------------------------------------------------


class TeacherClassItem(BaseModel):
    """Assigned class item for a teacher (API-062)."""

    id: UUID
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    is_primary: bool
    is_active: bool
    created_at: datetime


class TeacherClassesResponse(BaseModel):
    """GET /api/v1/teachers/{user_id}/classes response (API-062)."""

    user_id: UUID
    allow_multiple_classes: bool
    items: list[TeacherClassItem]


class TeacherClassAssignmentInput(BaseModel):
    """Single class assignment item inside PUT /api/v1/teachers/{user_id}/classes."""

    batch_id: UUID
    is_primary: bool = False


class TeacherClassesReplaceRequest(BaseModel):
    """PUT /api/v1/teachers/{user_id}/classes payload (API-063)."""

    assignments: list[TeacherClassAssignmentInput]


class TeacherClassReplacedItem(BaseModel):
    """Replaced class assignment row (API-063)."""

    id: UUID
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    is_primary: bool


class TeacherClassesReplaceResponse(BaseModel):
    """PUT /api/v1/teachers/{user_id}/classes response (API-063)."""

    user_id: UUID
    items: list[TeacherClassReplacedItem]


class TeacherFeeHeadPermItem(BaseModel):
    """Permitted fee head item for a teacher (API-064)."""

    id: UUID
    fee_head_id: UUID
    head_name: str
    is_monthly: bool
    is_active: bool


class TeacherFeeHeadPermsResponse(BaseModel):
    """GET /api/v1/teachers/{user_id}/fee-head-permissions response (API-064)."""

    user_id: UUID
    can_collect_fees: bool
    items: list[TeacherFeeHeadPermItem]


class TeacherFeeHeadPermsReplaceRequest(BaseModel):
    """PUT /api/v1/teachers/{user_id}/fee-head-permissions payload (API-065)."""

    fee_head_ids: list[UUID]


class TeacherFeeHeadPermsReplaceResponse(BaseModel):
    """PUT /api/v1/teachers/{user_id}/fee-head-permissions response (API-065)."""

    user_id: UUID
    fee_head_ids: list[UUID]


# ---------------------------------------------------------------------------
# API-066..API-068: Handover Summary & Dedicated Teacher Schemas
# ---------------------------------------------------------------------------


class HandoverByPaymentMode(BaseModel):
    """Payment mode breakdown for End-of-Day Handover Summary (API-066)."""

    cash: MoneyDecimal
    upi: MoneyDecimal
    bank_transfer: MoneyDecimal


class HandoverSummaryResponse(BaseModel):
    """GET /api/v1/fees/handover-summary response (API-066)."""

    date: date
    teacher_id: UUID | None
    total_collected: MoneyDecimal
    receipt_count: int
    by_payment_mode: HandoverByPaymentMode


class TeacherAssignedClassItem(BaseModel):
    """Assigned class KPI summary inside TeacherDashboardResponse (API-067)."""

    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    is_primary: bool
    active_student_count: int
    today_present_count: int
    today_late_count: int
    today_absent_count: int
    today_marked_count: int


class TeacherDashboardResponse(BaseModel):
    """GET /api/v1/teacher/dashboard response (API-067). Omits handover_summary when can_collect_fees=False."""

    schema_name: str = "TeacherDashboardResponse"
    institute_type: InstituteType
    can_collect_fees: bool
    today_date: date
    assigned_classes: list[TeacherAssignedClassItem]
    handover_summary: HandoverSummaryResponse | None = None


class TeacherPermittedFeeBalance(BaseModel):
    """Permitted fee head balance for a student when teacher can_collect_fees=True."""

    fee_head_id: UUID
    head_name: str
    is_monthly: bool
    amount_due: MoneyDecimal
    total_paid: MoneyDecimal
    balance_remaining: MoneyDecimal


class TeacherStudentItem(BaseModel):
    """Dedicated TeacherStudentResponse row (API-068). Omits fee fields when can_collect_fees=False."""

    id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    status: StudentStatusType
    permitted_fee_balances: list[TeacherPermittedFeeBalance] | None = None


class TeacherStudentListResponse(BaseModel):
    """GET /api/v1/teacher/students response (API-068)."""

    schema_name: str = "TeacherStudentResponse"
    items: list[TeacherStudentItem]
    total: int
