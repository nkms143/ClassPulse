"""Executive dashboard summary service (REQ-013, EDGE-012, EDGE-016)."""

from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.utils import (
    build_whatsapp_url,
    current_month_ist,
    is_month_overdue,
    iter_months_inclusive,
    month_start_end,
    today_ist,
)
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.fee_receipt import FeeReceipt
from app.models.non_billing_month import NonBillingMonth
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.user import User
from app.schemas.dashboard import (
    AbsentStudentItem,
    CurrentMonthFeesSummary,
    DashboardSummaryResponse,
    OverdueStudentItem,
    PresentOrLateStudentItem,
    TodayAttendanceSummary,
    UnmarkedBatchItem,
)
from app.services.fee_history_service import is_non_billing_month, resolve_month_amount_due
from app.services.settings_service import get_institute_by_id


async def get_dashboard_summary(
    db: AsyncSession,
    *,
    fee_month: str | None,
    actor: User,
) -> DashboardSummaryResponse:
    """Compute real-time institute KPIs, unmarked batches, and overdue students (API-028)."""
    today = today_ist()
    target_month = fee_month or current_month_ist()
    current_ist_month = current_month_ist()
    _, target_month_end = month_start_end(target_month)

    # 1. Active students & active batches
    active_students_rows = (
        await db.execute(
            select(Student, Batch.batch_name)
            .join(Batch, Student.batch_id == Batch.id)
            .where(Student.institute_id == actor.institute_id, Student.status == "Active")
            .order_by(Student.student_code.asc())
        )
    ).all()
    total_active_students = len(active_students_rows)

    active_count_by_batch: dict[UUID, int] = defaultdict(int)
    for stu, _ in active_students_rows:
        active_count_by_batch[stu.batch_id] += 1

    active_batches = (
        await db.execute(
            select(Batch)
            .where(Batch.institute_id == actor.institute_id, Batch.is_active.is_(True))
            .order_by(Batch.batch_name.asc())
        )
    ).scalars().all()

    # 2. Today's attendance summary
    today_att_rows = (
        await db.execute(
            select(Attendance, Student, Batch.batch_name)
            .join(Student, Attendance.student_id == Student.id)
            .join(Batch, Attendance.batch_id == Batch.id)
            .where(
                Attendance.institute_id == actor.institute_id,
                Attendance.attendance_date == today,
            )
            .order_by(Student.student_code.asc())
        )
    ).all()

    present_count = 0
    late_count = 0
    absent_count = 0
    marked_batch_ids: set[UUID] = set()
    present_or_late: list[PresentOrLateStudentItem] = []
    absent_students: list[AbsentStudentItem] = []

    for att, stu, batch_name in today_att_rows:
        marked_batch_ids.add(att.batch_id)
        if att.status == "Present":
            present_count += 1
            present_or_late.append(
                PresentOrLateStudentItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    full_name=stu.full_name,
                    batch_name=batch_name,
                    status="Present",
                )
            )
        elif att.status == "Late":
            late_count += 1
            present_or_late.append(
                PresentOrLateStudentItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    full_name=stu.full_name,
                    batch_name=batch_name,
                    status="Late",
                )
            )
        elif att.status == "Absent":
            absent_count += 1
            absent_students.append(
                AbsentStudentItem(
                    attendance_id=att.id,
                    student_id=stu.id,
                    student_code=stu.student_code,
                    full_name=stu.full_name,
                    parent_whatsapp=stu.parent_whatsapp,
                    batch_name=batch_name,
                    alert_sent=att.alert_sent,
                )
            )

    total_marked = present_count + late_count + absent_count
    attendance_pct = (
        0.0 if total_marked == 0 else round((present_count + late_count) / total_marked * 100, 2)
    )

    unmarked_batches = [
        UnmarkedBatchItem(
            batch_id=b.id,
            batch_name=b.batch_name,
            active_student_count=active_count_by_batch.get(b.id, 0),
        )
        for b in active_batches
        if b.id not in marked_batch_ids
    ]

    # 3. Current month fees summary (for target_month) + non-billing & fee history lookup
    nb_rows = (
        await db.execute(
            select(NonBillingMonth.batch_id, NonBillingMonth.fee_month).where(
                NonBillingMonth.institute_id == actor.institute_id
            )
        )
    ).all()
    non_billing_set = {
        (nb_bid, nb_month) for nb_bid, nb_month in nb_rows if isinstance(nb_month, str)
    }

    hist_rows = (
        await db.execute(
            select(StudentFeeHistory)
            .where(StudentFeeHistory.institute_id == actor.institute_id)
            .order_by(StudentFeeHistory.effective_from.asc())
        )
    ).scalars().all()
    history_by_student: dict[UUID, list[StudentFeeHistory]] = defaultdict(list)
    for hr in hist_rows:
        if hasattr(hr, "student_id"):
            history_by_student[hr.student_id].append(hr)

    month_receipts = (
        await db.execute(
            select(FeeReceipt)
            .where(
                FeeReceipt.institute_id == actor.institute_id,
                FeeReceipt.fee_month == target_month,
                FeeReceipt.status != "Voided",
            )
            .order_by(FeeReceipt.created_at.asc())
        )
    ).scalars().all()

    month_receipts_by_student: dict[UUID, list[FeeReceipt]] = defaultdict(list)
    for r in month_receipts:
        month_receipts_by_student[r.student_id].append(r)

    total_collected = sum((r.amount_paid for r in month_receipts), Decimal("0.00"))
    total_discount = sum(
        (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in month_receipts),
        Decimal("0.00"),
    )
    total_pending = Decimal("0.00")

    # Evaluate active students enrolled on or before target_month_end plus any student with valid receipts in target_month
    active_student_map = {stu.id: stu for stu, _ in active_students_rows}
    evaluated_ids: set[UUID] = set()
    for stu, _ in active_students_rows:
        if stu.enrollment_date <= target_month_end:
            evaluated_ids.add(stu.id)
    evaluated_ids.update(month_receipts_by_student.keys())

    # If any non-active student paid in target_month, fetch their monthly_fee_amount fallback if needed
    for sid in evaluated_ids:
        rcpts = month_receipts_by_student.get(sid, [])
        if rcpts:
            amt_due = rcpts[0].amount_due
        else:
            stu = active_student_map[sid]
            if is_non_billing_month(non_billing_set, batch_id=stu.batch_id, fee_month=target_month):
                continue
            resolved_due = resolve_month_amount_due(
                history_by_student.get(sid, []),
                fee_month=target_month,
                fallback_amount=stu.monthly_fee_amount,
            )
            if resolved_due is None:
                continue
            amt_due = resolved_due
        paid = sum((r.amount_paid for r in rcpts), Decimal("0.00"))
        disc = sum(
            (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in rcpts),
            Decimal("0.00"),
        )
        total_pending += max(Decimal("0.00"), amt_due - (paid + disc))

    total_billed = total_collected + total_discount + total_pending
    collection_pct = (
        0.0 if total_billed == Decimal("0.00") else round(float(total_collected / total_billed * 100), 2)
    )

    # 4. Overdue students across current and prior unpaid months (from enrollment_date up to current_ist_month)
    institute = await get_institute_by_id(db, actor.institute_id)
    all_valid_receipts = (
        await db.execute(
            select(FeeReceipt)
            .where(
                FeeReceipt.institute_id == actor.institute_id,
                FeeReceipt.status != "Voided",
            )
            .order_by(FeeReceipt.created_at.asc())
        )
    ).scalars().all()

    receipts_by_stu_month: dict[tuple[UUID, str], list[FeeReceipt]] = defaultdict(list)
    for r in all_valid_receipts:
        receipts_by_stu_month[(r.student_id, r.fee_month)].append(r)

    overdue_students: list[OverdueStudentItem] = []
    overdue_amount = Decimal("0.00")
    all_time_pending_amount = Decimal("0.00")
    for stu, batch_name in active_students_rows:
        stu_hist = history_by_student.get(stu.id, [])
        for m_str in iter_months_inclusive(stu.enrollment_date, current_ist_month):
            rcpts = receipts_by_stu_month.get((stu.id, m_str), [])
            if not rcpts and is_non_billing_month(
                non_billing_set, batch_id=stu.batch_id, fee_month=m_str
            ):
                continue
            resolved_due = resolve_month_amount_due(
                stu_hist, fee_month=m_str, fallback_amount=stu.monthly_fee_amount
            )
            if not rcpts and resolved_due is None:
                continue
            amt_due = rcpts[0].amount_due if rcpts else (resolved_due or stu.monthly_fee_amount)
            amt_paid = sum((r.amount_paid for r in rcpts), Decimal("0.00"))
            amt_disc = sum(
                (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in rcpts),
                Decimal("0.00"),
            )
            bal = max(Decimal("0.00"), amt_due - (amt_paid + amt_disc))
            all_time_pending_amount += bal
            overdue, due_date, days_overdue = is_month_overdue(
                m_str, stu.billing_cycle_day, bal, today
            )
            if overdue:
                overdue_amount += bal
                if actor.role == "viewer":
                    wa_url = None
                else:
                    msg = (
                        f"Dear {stu.parent_name}, fee reminder for {stu.full_name} "
                        f"({stu.student_code}) for {m_str}: Pending amount is INR {bal:,.2f}. "
                        f"Please pay via UPI ID: {institute.upi_id}."
                    )
                    wa_url = build_whatsapp_url(stu.parent_whatsapp, msg)

                overdue_students.append(
                    OverdueStudentItem(
                        student_id=stu.id,
                        student_code=stu.student_code,
                        full_name=stu.full_name,
                        parent_name=stu.parent_name,
                        parent_whatsapp=stu.parent_whatsapp,
                        batch_id=stu.batch_id,
                        batch_name=batch_name,
                        fee_month=m_str,
                        due_date=due_date,
                        days_overdue=days_overdue,
                        amount_due=amt_due,
                        amount_paid=amt_paid,
                        discount_amount=amt_disc,
                        balance_remaining=bal,
                        whatsapp_reminder_url=wa_url,
                    )
                )

    overdue_students.sort(key=lambda x: (-x.days_overdue, x.fee_month, x.student_code))

    return DashboardSummaryResponse(
        total_active_students=total_active_students,
        today_date=today,
        today_attendance=TodayAttendanceSummary(
            present_count=present_count,
            late_count=late_count,
            absent_count=absent_count,
            total_marked=total_marked,
            attendance_percentage=attendance_pct,
            present_or_late_students=present_or_late,
            absent_students=absent_students,
            unmarked_batches=unmarked_batches,
        ),
        current_month_fees=CurrentMonthFeesSummary(
            fee_month=target_month,
            total_collected=total_collected,
            total_discount=total_discount,
            total_pending=total_pending,
            collection_percentage=collection_pct,
        ),
        overdue_students=overdue_students,
        overdue_amount=overdue_amount.quantize(Decimal("0.01")),
        all_time_pending_amount=all_time_pending_amount.quantize(Decimal("0.01")),
    )
