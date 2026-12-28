"""Student schemas (API-011, API-012, API-013, API-014)."""

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.utils import MIN_OPERATIONAL_DATE, normalize_indian_phone, today_ist
from app.schemas.common import (
    NON_WHITESPACE_REGEX,
    MoneyDecimal,
    StudentStatusType,
    strip_if_str,
)

STRICT_DATE_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")

WhatsAppOptInSourceType = Literal["admission_form", "paper_form", "whatsapp_reply", "verbal_office"]
WhatsAppOptOutReasonType = Literal["MANUAL_OPTOUT", "PROVIDER_OPTOUT", "NUMBER_CHANGED"]

READ_ONLY_WHATSAPP_CONSENT_FIELDS = (
    "whatsapp_opt_in_at",
    "whatsapp_opt_in_by",
    "whatsapp_opt_out_at",
    "whatsapp_opt_out_reason",
)


def _reject_readonly_consent_fields(data: object) -> object:
    if isinstance(data, dict):
        present = [k for k in READ_ONLY_WHATSAPP_CONSENT_FIELDS if k in data]
        if present:
            raise ValueError(
                f"Read-only field(s) cannot be submitted: {', '.join(present)}"
            )
    return data


class StudentListItem(BaseModel):
    """Student directory row (API-011)."""

    id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    date_of_birth: date | None = None
    enrollment_date: date
    status: StudentStatusType
    whatsapp_opt_in: bool = False
    whatsapp_opt_in_at: datetime | None = None
    whatsapp_opt_in_by: UUID | None = None
    whatsapp_opt_in_source: WhatsAppOptInSourceType | None = None
    whatsapp_opt_in_note: str | None = None
    whatsapp_opt_out_at: datetime | None = None
    whatsapp_opt_out_reason: WhatsAppOptOutReasonType | None = None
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
    batch_academic_year: str | None = None
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    date_of_birth: date | None = None
    enrollment_date: date
    status: StudentStatusType
    whatsapp_opt_in: bool = False
    whatsapp_opt_in_at: datetime | None = None
    whatsapp_opt_in_by: UUID | None = None
    whatsapp_opt_in_source: WhatsAppOptInSourceType | None = None
    whatsapp_opt_in_note: str | None = None
    whatsapp_opt_out_at: datetime | None = None
    whatsapp_opt_out_reason: WhatsAppOptOutReasonType | None = None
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
    monthly_fee_amount: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    billing_cycle_day: int = Field(ge=1, le=31)
    date_of_birth: date | None = None
    enrollment_date: date
    status: StudentStatusType = "Active"
    whatsapp_opt_in: bool = False
    whatsapp_opt_in_source: WhatsAppOptInSourceType | None = None
    whatsapp_opt_in_note: str | None = Field(default=None, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def reject_readonly_fields(cls, data: object) -> object:
        return _reject_readonly_consent_fields(data)

    @field_validator("whatsapp_opt_in_note", mode="before")
    @classmethod
    def _strip_opt_in_note(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v

    @field_validator("full_name", "parent_name", mode="before")
    @classmethod
    def _strip_strings(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("parent_whatsapp")
    @classmethod
    def validate_and_normalize_phone(cls, v: str) -> str:
        return normalize_indian_phone(v)

    @field_validator("enrollment_date", "date_of_birth", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("Date must follow YYYY-MM-DD format")
        return v

    @field_validator("date_of_birth")
    @classmethod
    def validate_dob_bounds(cls, v: date | None) -> date | None:
        if v is not None and v > today_ist():
            raise ValueError("date_of_birth cannot be in the future")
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
    batch_academic_year: str | None = None
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    date_of_birth: date | None = None
    enrollment_date: date
    status: StudentStatusType
    whatsapp_opt_in: bool = False
    whatsapp_opt_in_at: datetime | None = None
    whatsapp_opt_in_by: UUID | None = None
    whatsapp_opt_in_source: WhatsAppOptInSourceType | None = None
    whatsapp_opt_in_note: str | None = None
    whatsapp_opt_out_at: datetime | None = None
    whatsapp_opt_out_reason: WhatsAppOptOutReasonType | None = None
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
    monthly_fee_amount: Decimal | None = Field(default=None, ge=0, le=1000000, decimal_places=2)
    billing_cycle_day: int | None = Field(default=None, ge=1, le=31)
    date_of_birth: date | None = None
    enrollment_date: date | None = None
    status: StudentStatusType | None = None
    whatsapp_opt_in: bool | None = None
    whatsapp_opt_in_source: WhatsAppOptInSourceType | None = None
    whatsapp_opt_in_note: str | None = Field(default=None, max_length=200)
    confirm_override_provider_optout: bool = False

    @model_validator(mode="before")
    @classmethod
    def reject_readonly_fields(cls, data: object) -> object:
        return _reject_readonly_consent_fields(data)

    @field_validator("whatsapp_opt_in_note", mode="before")
    @classmethod
    def _strip_opt_in_note(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v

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

    @field_validator("enrollment_date", "date_of_birth", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("Date must follow YYYY-MM-DD format")
        return v

    @field_validator("date_of_birth")
    @classmethod
    def validate_dob_bounds(cls, v: date | None) -> date | None:
        if v is not None and v > today_ist():
            raise ValueError("date_of_birth cannot be in the future")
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
    batch_academic_year: str | None = None
    monthly_fee_amount: MoneyDecimal
    billing_cycle_day: int
    date_of_birth: date | None = None
    enrollment_date: date
    status: StudentStatusType
    whatsapp_opt_in: bool = False
    whatsapp_opt_in_at: datetime | None = None
    whatsapp_opt_in_by: UUID | None = None
    whatsapp_opt_in_source: WhatsAppOptInSourceType | None = None
    whatsapp_opt_in_note: str | None = None
    whatsapp_opt_out_at: datetime | None = None
    whatsapp_opt_out_reason: WhatsAppOptOutReasonType | None = None
    updated_by: UUID
    updated_at: datetime


class StudentBirthdayItem(BaseModel):
    """Upcoming/today student birthday entry (API-042)."""

    student_id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    date_of_birth: date
    birthday_date: date
    turns_age: int
    last_sent_at: datetime | None = None


class StudentBirthdaysResponse(BaseModel):
    """GET /api/v1/students/birthdays response (API-042)."""

    today_date: date
    days_ahead: int
    items: list[StudentBirthdayItem]


class MessageRecipientItem(BaseModel):
    """Student/parent WhatsApp messaging recipient row (API-043)."""

    student_id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    status: StudentStatusType
    last_sent_at: datetime | None = None


class MessageRecipientsResponse(BaseModel):
    """GET /api/v1/messages/recipients response (API-043)."""

    items: list[MessageRecipientItem]
    total: int


class MessageLogSentRequest(BaseModel):
    """POST /api/v1/messages/log-sent payload."""

    student_id: UUID
    message_type: str = Field(min_length=1, max_length=30, pattern=NON_WHITESPACE_REGEX)
    context_key: str = Field(min_length=1, max_length=64, pattern=NON_WHITESPACE_REGEX)

    @field_validator("message_type", "context_key", mode="before")
    @classmethod
    def _strip_fields(cls, v: object) -> object:
        return strip_if_str(v)


class MessageLogSentResponse(BaseModel):
    """POST /api/v1/messages/log-sent response."""

    id: UUID
    student_id: UUID
    message_type: str
    context_key: str
    sent_by: UUID
    sent_at: datetime


class BulkWhatsAppConsentRequest(BaseModel):
    """POST /api/v1/students/whatsapp-consent/bulk payload (API-077)."""

    batch_id: UUID
    student_ids: list[UUID] | None = Field(default=None, max_length=100)
    consent_source: WhatsAppOptInSourceType
    consent_note: str = Field(min_length=1, max_length=200, pattern=NON_WHITESPACE_REGEX)
    confirmed: bool

    @field_validator("consent_note", mode="before")
    @classmethod
    def _strip_consent_note(cls, v: object) -> object:
        return strip_if_str(v)

    @model_validator(mode="after")
    def validate_confirmed(self) -> "BulkWhatsAppConsentRequest":
        if self.confirmed is not True:
            raise ValueError("confirmed must be true to apply bulk WhatsApp consent")
        return self


class BulkWhatsAppConsentResponse(BaseModel):
    """POST /api/v1/students/whatsapp-consent/bulk response (API-077)."""

    batch_id: UUID
    updated_count: int
    skipped_provider_optout_count: int
    already_opted_in_count: int
