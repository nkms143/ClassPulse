"""Exam & exam score schemas (API-044..API-048)."""

import re
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import AttendanceStatusType, NON_WHITESPACE_REGEX, MoneyDecimal, strip_if_str

STRICT_DATE_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")


class ExamListItem(BaseModel):
    """Exam directory row (API-044)."""

    id: UUID
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    exam_name: str
    exam_date: date
    max_marks: MoneyDecimal
    scored_count: int
    created_at: datetime
    updated_at: datetime


class ExamListResponse(BaseModel):
    """GET /api/v1/exams paginated response (API-044)."""

    items: list[ExamListItem]
    total: int
    page: int
    page_size: int


class ExamCreateRequest(BaseModel):
    """POST /api/v1/exams payload (API-045)."""

    batch_id: UUID
    exam_name: str = Field(min_length=2, max_length=150, pattern=NON_WHITESPACE_REGEX)
    exam_date: date
    max_marks: Decimal = Field(gt=0, le=10000, decimal_places=2)

    @field_validator("exam_name", mode="before")
    @classmethod
    def _strip_exam_name(cls, v: object) -> object:
        return strip_if_str(v)

    @field_validator("exam_date", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("exam_date must follow YYYY-MM-DD format")
        return v


class ExamCreateResponse(BaseModel):
    """POST /api/v1/exams response (API-045)."""

    id: UUID
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    exam_name: str
    exam_date: date
    max_marks: MoneyDecimal
    created_by: UUID
    updated_by: UUID
    created_at: datetime
    updated_at: datetime


class ExamSummaryInfo(BaseModel):
    """Exam metadata header embedded in GET /api/v1/exams/{exam_id}/scores (API-046)."""

    id: UUID
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    exam_name: str
    exam_date: date
    max_marks: MoneyDecimal


class ExamScoreRosterItem(BaseModel):
    """Per-student score entry inside GET /api/v1/exams/{exam_id}/scores (API-046)."""

    id: UUID | None = None
    student_id: UUID
    student_code: str
    student_name: str
    parent_whatsapp: str
    marks_obtained: MoneyDecimal | None = None
    is_absent: bool = False
    remarks: str | None = None
    alert_sent: bool = False
    alert_sent_at: datetime | None = None
    attendance_status: AttendanceStatusType | None = None
    updated_at: datetime | None = None


class ExamScoresResponse(BaseModel):
    """GET /api/v1/exams/{exam_id}/scores response (API-046)."""

    exam: ExamSummaryInfo
    items: list[ExamScoreRosterItem]


class ExamScoreBulkRecord(BaseModel):
    """Single student score entry inside PUT /api/v1/exams/{exam_id}/scores/bulk (API-047)."""

    student_id: UUID
    marks_obtained: Decimal = Field(ge=0, le=10000, decimal_places=2)
    is_absent: bool = False
    remarks: str | None = Field(default=None, max_length=255)


class ExamScoresBulkRequest(BaseModel):
    """PUT /api/v1/exams/{exam_id}/scores/bulk payload (API-047)."""

    scores: list[ExamScoreBulkRecord] = Field(min_length=1)


class ExamScoreBulkItem(BaseModel):
    """Updated score item returned by PUT /api/v1/exams/{exam_id}/scores/bulk (API-047)."""

    id: UUID
    student_id: UUID
    marks_obtained: MoneyDecimal
    is_absent: bool
    remarks: str | None
    alert_sent: bool
    alert_sent_at: datetime | None
    updated_at: datetime


class ExamScoresBulkResponse(BaseModel):
    """PUT /api/v1/exams/{exam_id}/scores/bulk response (API-047)."""

    exam_id: UUID
    updated_count: int
    items: list[ExamScoreBulkItem]


class ExamScoreAlertResponse(BaseModel):
    """PATCH /api/v1/exams/{exam_id}/scores/{student_id}/alert-sent response (API-048)."""

    exam_id: UUID
    student_id: UUID
    alert_sent: bool
    alert_sent_at: datetime
    whatsapp_url: str
