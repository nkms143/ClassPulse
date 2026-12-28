"""Fee ledger, receipt, void, and WhatsApp reminder schemas (API-019..API-027)."""

import re
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import (
    FEE_MONTH_REGEX,
    NON_WHITESPACE_REGEX,
    LedgerStatusType,
    MoneyDecimal,
    PaymentModeType,
    ReceiptStatusType,
)

STRICT_DATE_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")


class FeeLedgerReceiptItem(BaseModel):
    """Embedded receipt inside monthly fee ledger student row."""

    id: UUID
    receipt_no: str
    amount_paid: MoneyDecimal
    discount_amount: MoneyDecimal = Decimal("0.00")
    discount_reason: str | None = None
    payment_mode: PaymentModeType
    transaction_ref_no: str | None
    payment_date: date
    status: ReceiptStatusType
    void_reason: str | None
    payment_group_key: str | None = None
    created_at: datetime


class FeeLedgerStudentItem(BaseModel):
    """Student monthly fee ledger row (API-019)."""

    student_id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    academic_year: str | None = None
    fee_head_id: UUID | None = None
    head_name: str = "Tuition Fee"
    fee_head_name: str = "Tuition Fee"
    is_monthly: bool = True
    fee_month: str
    due_date: date | None = None
    is_overdue: bool
    amount_due: MoneyDecimal
    total_paid: MoneyDecimal
    total_discount: MoneyDecimal = Decimal("0.00")
    balance_remaining: MoneyDecimal
    ledger_status: LedgerStatusType
    receipts: list[FeeLedgerReceiptItem]


class FeeLedgerResponse(BaseModel):
    """GET /api/v1/fees/ledger response (API-019)."""

    fee_month: str
    items: list[FeeLedgerStudentItem]
    total: int
    page: int
    page_size: int


class FeeReceiptListItem(BaseModel):
    """Receipt row inside GET /api/v1/fees/receipts (API-020)."""

    id: UUID
    receipt_no: str
    student_id: UUID
    student_code: str
    student_name: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    fee_head_id: UUID | None = None
    head_name: str = "Tuition Fee"
    fee_month: str
    payment_group_key: str | None = None
    amount_due: MoneyDecimal
    amount_paid: MoneyDecimal
    discount_amount: MoneyDecimal = Decimal("0.00")
    discount_reason: str | None = None
    payment_mode: PaymentModeType
    transaction_ref_no: str | None
    payment_date: date
    status: ReceiptStatusType
    remarks: str | None
    void_reason: str | None
    voided_by: UUID | None
    voided_at: datetime | None
    created_by: UUID
    created_at: datetime


class FeeReceiptListResponse(BaseModel):
    """GET /api/v1/fees/receipts paginated response (API-020)."""

    items: list[FeeReceiptListItem]
    total: int
    page: int
    page_size: int


class FeeReceiptCreateRequest(BaseModel):
    """POST /api/v1/fees/receipts payload (API-021)."""

    student_id: UUID
    fee_head_id: UUID | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    fee_month: str = Field(pattern=FEE_MONTH_REGEX)
    amount_paid: Decimal = Field(gt=0, le=1000000, decimal_places=2)
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=0, le=1000000, decimal_places=2)
    discount_reason: str | None = Field(default=None, max_length=255)
    payment_mode: PaymentModeType
    transaction_ref_no: str | None = Field(default=None, max_length=100)
    payment_date: date
    remarks: str | None = Field(default=None, max_length=500)

    @field_validator("payment_date", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("payment_date must follow YYYY-MM-DD format")
        return v


class FeeReceiptCreateResponse(BaseModel):
    """POST /api/v1/fees/receipts response (API-021)."""

    id: UUID
    receipt_no: str
    student_id: UUID
    student_code: str
    student_name: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    fee_head_id: UUID | None = None
    head_name: str = "Tuition Fee"
    fee_month: str
    idempotency_key: str | None = None
    amount_due: MoneyDecimal
    amount_paid: MoneyDecimal
    discount_amount: MoneyDecimal = Decimal("0.00")
    discount_reason: str | None = None
    balance_remaining: MoneyDecimal
    payment_mode: PaymentModeType
    transaction_ref_no: str | None
    payment_date: date
    status: ReceiptStatusType
    remarks: str | None
    created_by: UUID
    updated_by: UUID
    created_at: datetime
    updated_at: datetime


class FeeReceiptVoidRequest(BaseModel):
    """POST /api/v1/fees/receipts/{receipt_id}/void payload (API-022)."""

    void_reason: str = Field(min_length=1, max_length=500, pattern=NON_WHITESPACE_REGEX)


class FeeReceiptVoidResponse(BaseModel):
    """POST /api/v1/fees/receipts/{receipt_id}/void response (API-022)."""

    id: UUID
    receipt_no: str
    status: ReceiptStatusType
    void_reason: str
    voided_by: UUID
    voided_at: datetime
    updated_by: UUID
    updated_at: datetime


class FeeReminderLinkResponse(BaseModel):
    """GET /api/v1/fees/reminder-link response (API-027)."""

    student_id: UUID
    student_name: str
    fee_head_name: str = "Tuition Fee"
    fee_month: str
    pending_amount: MoneyDecimal
    upi_id: str
    whatsapp_url: str


class PriorDueStudentItem(BaseModel):
    """Per-student prior-month unpaid balance item (API-039)."""

    student_id: UUID
    student_code: str
    full_name: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    prior_due_amount: MoneyDecimal
    overdue_months: list[str]


class PriorDuesResponse(BaseModel):
    """GET /api/v1/fees/prior-dues response (API-039)."""

    before_month: str
    total_prior_due_amount: MoneyDecimal
    total_students_with_prior_dues: int
    items: list[PriorDueStudentItem]


class BulkFeeReceiptItemRequest(BaseModel):
    """Single line item inside POST /api/v1/fees/receipts/bulk."""

    fee_head_id: UUID
    fee_month: str = Field(pattern=FEE_MONTH_REGEX)
    amount_paid: Decimal = Field(gt=0, le=1000000, decimal_places=2)
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=0, le=1000000, decimal_places=2)
    discount_reason: str | None = Field(default=None, max_length=255)


class BulkFeeReceiptCreateRequest(BaseModel):
    """POST /api/v1/fees/receipts/bulk payload."""

    student_id: UUID
    payment_mode: PaymentModeType
    transaction_ref_no: str | None = Field(default=None, max_length=100)
    payment_date: date
    remarks: str | None = Field(default=None, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=100)
    items: list[BulkFeeReceiptItemRequest] = Field(min_length=1, max_length=36)

    @field_validator("payment_date", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("payment_date must follow YYYY-MM-DD format")
        return v

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def validate_idempotency_key(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                raise ValueError("idempotency_key cannot be blank")
            return stripped
        return v


class BulkFeeReceiptResponse(BaseModel):
    """POST /api/v1/fees/receipts/bulk response."""

    student_id: UUID
    payment_group_key: str | None = None
    total_paid: MoneyDecimal
    receipt_count: int
    receipts: list[FeeReceiptCreateResponse]


class BulkReceiptPdfRequest(BaseModel):
    """POST /api/v1/fees/receipts/bulk-pdf payload."""

    receipt_ids: list[UUID] = Field(min_length=1, max_length=36)
