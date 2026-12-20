"""Dashboard summary schemas (API-028)."""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import MoneyDecimal


class PresentOrLateStudentItem(BaseModel):
    """Student marked Present or Late today."""

    student_id: UUID
    student_code: str
    full_name: str
    batch_name: str
    status: Literal["Present", "Late"]


class AbsentStudentItem(BaseModel):
    """Student marked Absent today with 1-click alert metadata."""

    attendance_id: UUID
    student_id: UUID
    student_code: str
    full_name: str
    parent_whatsapp: str
    batch_name: str
    alert_sent: bool


class UnmarkedBatchItem(BaseModel):
    """Active batch with no attendance recorded today."""

    batch_id: UUID
    batch_name: str
    active_student_count: int


class TodayAttendanceSummary(BaseModel):
    """Today's attendance KPI breakdown."""

    present_count: int
    late_count: int
    absent_count: int
    total_marked: int
    attendance_percentage: float
    present_or_late_students: list[PresentOrLateStudentItem]
    absent_students: list[AbsentStudentItem]
    unmarked_batches: list[UnmarkedBatchItem]


class DashboardCollectedByHeadItem(BaseModel):
    """Per-fee-head collection breakdown for current month."""

    fee_head_id: UUID
    head_name: str
    is_monthly: bool
    total_collected: MoneyDecimal


class CurrentMonthFeesSummary(BaseModel):
    """Current month fee collection summary."""

    fee_month: str
    total_collected: MoneyDecimal
    total_discount: MoneyDecimal = Decimal("0.00")
    total_pending: MoneyDecimal
    collection_percentage: float
    collected_by_head: list[DashboardCollectedByHeadItem] = Field(default_factory=list)


class OverdueStudentItem(BaseModel):
    """Student with unpaid balance > 7 days past clamped billing cycle due date."""

    student_id: UUID
    student_code: str
    full_name: str
    parent_name: str
    parent_whatsapp: str
    batch_id: UUID
    batch_name: str
    fee_head_id: UUID | None = None
    head_name: str = "Tuition Fee"
    is_monthly: bool = True
    fee_month: str
    due_date: date
    days_overdue: int
    amount_due: MoneyDecimal
    amount_paid: MoneyDecimal
    discount_amount: MoneyDecimal = Decimal("0.00")
    balance_remaining: MoneyDecimal
    whatsapp_reminder_url: str | None


class DashboardSummaryResponse(BaseModel):
    """GET /api/v1/dashboard/summary response (API-028)."""

    total_active_students: int
    today_date: date
    today_attendance: TodayAttendanceSummary
    current_month_fees: CurrentMonthFeesSummary
    overdue_students: list[OverdueStudentItem]
    overdue_amount: MoneyDecimal
    all_time_pending_amount: MoneyDecimal
