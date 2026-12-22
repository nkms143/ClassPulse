"""Attendance schemas (API-015, API-016, API-017, API-018)."""

import re
from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import AttendanceStatusType

STRICT_DATE_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")


class AttendanceSheetStudentItem(BaseModel):
    """Single student row inside GET /api/v1/attendance/sheet."""

    student_id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    attendance_id: UUID | None
    attendance_code: str | None
    status: AttendanceStatusType
    is_saved: bool
    alert_sent: bool


class AttendanceSheetResponse(BaseModel):
    """GET /api/v1/attendance/sheet response (API-015)."""

    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    attendance_date: date
    is_editable: bool
    students: list[AttendanceSheetStudentItem]


class AttendanceBulkItemInput(BaseModel):
    """Individual student status entry in bulk upsert payload."""

    student_id: UUID
    status: AttendanceStatusType


class AttendanceBulkRequest(BaseModel):
    """PUT /api/v1/attendance/bulk payload (API-016)."""

    batch_id: UUID
    attendance_date: date
    records: list[AttendanceBulkItemInput] = Field(min_length=1)

    @field_validator("attendance_date", mode="before")
    @classmethod
    def validate_date_format(cls, v: object) -> object:
        if isinstance(v, str) and not STRICT_DATE_RE.fullmatch(v):
            raise ValueError("attendance_date must follow YYYY-MM-DD format")
        return v

    @model_validator(mode="after")
    def validate_unique_students(self) -> "AttendanceBulkRequest":
        seen: set[UUID] = set()
        for item in self.records:
            if item.student_id in seen:
                raise ValueError("Duplicate student_id in attendance records payload.")
            seen.add(item.student_id)
        return self


class AttendanceBulkRecordResponse(BaseModel):
    """Processed record inside PUT /api/v1/attendance/bulk response."""

    id: UUID
    attendance_code: str
    student_id: UUID
    student_code: str
    full_name: str
    status: AttendanceStatusType
    alert_sent: bool
    marked_by: UUID
    updated_at: datetime


class AttendanceBulkResponse(BaseModel):
    """PUT /api/v1/attendance/bulk response (API-016)."""

    batch_id: UUID
    attendance_date: date
    total_processed: int
    records: list[AttendanceBulkRecordResponse]


class AttendanceListItem(BaseModel):
    """Single attendance log row inside GET /api/v1/attendance."""

    id: UUID
    attendance_code: str
    attendance_date: date
    batch_id: UUID
    batch_name: str
    batch_academic_year: str | None = None
    student_id: UUID
    student_code: str
    student_name: str
    parent_whatsapp: str
    status: AttendanceStatusType
    marked_by: UUID
    marked_by_name: str
    alert_sent: bool
    alert_sent_at: datetime | None
    updated_at: datetime


class AttendanceListResponse(BaseModel):
    """GET /api/v1/attendance paginated response (API-017)."""

    items: list[AttendanceListItem]
    total: int
    page: int
    page_size: int


class AbsentAlertResponse(BaseModel):
    """POST /api/v1/attendance/{attendance_id}/absent-alert response (API-018)."""

    attendance_id: UUID
    alert_sent: bool
    alert_sent_at: datetime
    whatsapp_url: str
