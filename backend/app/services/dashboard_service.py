"""Executive dashboard summary service (REQ-013, EDGE-012, EDGE-016)."""

from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace
from typing import Protocol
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
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.non_billing_month import NonBillingMonth
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.student_fee_override import StudentFeeOverride
from app.models.user import User
from app.schemas.dashboard import (
    AbsentStudentItem,
    CurrentMonthFeesSummary,
    DashboardCollectedByHeadItem,
    DashboardSummaryResponse,
    OverdueStudentItem,
    PresentOrLateStudentItem,
    TodayAttendanceSummary,
    UnmarkedBatchItem,
)
from app.services.fee_history_service import (
    is_non_billing_month,
    month_first_day,
    resolve_month_amount_due,
)
from app.services.fee_service import (
    academic_session_bounds,
    resolve_non_monthly_session_due,
)
from app.services.settings_service import get_institute_by_id


class _FeeHeadLike(Protocol):
    id: UUID | None
    head_name: str
    is_monthly: bool
    is_system_default: bool
    is_active: bool


def _resolve_enrolled_override_for_month(
    overrides_asc: list[StudentFeeOverride], fee_month: str
) -> StudentFeeOverride | None:
    """Return latest StudentFeeOverride effective <= first day of fee_month if is_enrolled=True."""
    month_first = month_first_day(fee_month)
    latest: StudentFeeOverride | None = None
    for ov in overrides_asc:
        if ov.effective_from <= month_first:
            latest = ov
        else:
            break
    if latest is not None and latest.is_enrolled:
        return latest
    return None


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
    raw_active_students = (
        await db.execute(
            select(Student, Batch.batch_name, Batch.academic_year)
            .join(Batch, Student.batch_id == Batch.id)
            .where(Student.institute_id == actor.institute_id, Student.status == "Active")
            .order_by(Student.student_code.asc())
        )
    ).all()
    active_students_rows = [
        (row[0], row[1], row[2] if len(row) > 2 else None) for row in raw_active_students
    ]
    total_active_students = len(active_students_rows)

    active_count_by_batch: dict[UUID, int] = defaultdict(int)
    for stu, _, _ in active_students_rows:
        active_count_by_batch[stu.batch_id] += 1

    active_batches = (
        await db.execute(
            select(Batch)
            .where(Batch.institute_id == actor.institute_id, Batch.is_active.is_(True))
            .order_by(Batch.batch_name.asc())
        )
    ).scalars().all()

    # 2. Today's attendance summary
    raw_today_att = (
        await db.execute(
            select(Attendance, Student, Batch.batch_name, Batch.academic_year)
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

    for row in raw_today_att:
        att, stu, batch_name = row[0], row[1], row[2]
        batch_ay = row[3] if len(row) > 3 else None
        marked_batch_ids.add(att.batch_id)
        if att.status == "Present":
            present_count += 1
            present_or_late.append(
                PresentOrLateStudentItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    full_name=stu.full_name,
                    batch_name=batch_name,
                    batch_academic_year=batch_ay,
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
                    batch_academic_year=batch_ay,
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
                    batch_academic_year=batch_ay,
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
            batch_academic_year=getattr(b, "academic_year", None),
            active_student_count=active_count_by_batch.get(b.id, 0),
        )
        for b in active_batches
        if b.id not in marked_batch_ids and active_count_by_batch.get(b.id, 0) > 0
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

    # Load institute fee heads & student overrides for active monthly non-Tuition heads
    fh_rows = (
        await db.execute(select(FeeHead).where(FeeHead.institute_id == actor.institute_id))
    ).scalars().all()
    fh_map = {fh.id: fh for fh in fh_rows if isinstance(fh, FeeHead)}
    default_tuition_fh = next((fh for fh in fh_map.values() if fh.is_system_default), None)
    default_tuition_id = default_tuition_fh.id if default_tuition_fh is not None else None

    if fh_map:
        active_monthly_heads: list[_FeeHeadLike] = [
            fh for fh in fh_map.values() if fh.is_monthly and fh.is_active
        ]
        # Ensure Tuition comes first deterministically
        active_monthly_heads.sort(key=lambda h: (not h.is_system_default, h.head_name))
    else:
        active_monthly_heads = [
            SimpleNamespace(
                id=None,
                head_name="Tuition Fee",
                is_monthly=True,
                is_system_default=True,
                is_active=True,
            )
        ]

    non_tuition_monthly_head_ids = [
        fh.id for fh in active_monthly_heads if not fh.is_system_default and fh.id is not None
    ]
    overrides_by_stu_head: dict[tuple[UUID, UUID], list[StudentFeeOverride]] = defaultdict(list)
    if non_tuition_monthly_head_ids:
        ov_rows = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.institute_id == actor.institute_id,
                    StudentFeeOverride.fee_head_id.in_(non_tuition_monthly_head_ids),
                )
                .order_by(StudentFeeOverride.effective_from.asc())
            )
        ).scalars().all()
        for ov in ov_rows:
            if isinstance(ov, StudentFeeOverride):
                overrides_by_stu_head[(ov.student_id, ov.fee_head_id)].append(ov)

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

    month_receipts_by_stu_head: dict[tuple[UUID, UUID | None], list[FeeReceipt]] = defaultdict(list)
    for r in month_receipts:
        r_head_id = (getattr(r, "fee_head_id", None) or default_tuition_id) if fh_map else None
        month_receipts_by_stu_head[(r.student_id, r_head_id)].append(r)

    total_collected = sum((r.amount_paid for r in month_receipts), Decimal("0.00"))
    total_discount = sum(
        (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in month_receipts),
        Decimal("0.00"),
    )
    total_pending = Decimal("0.00")

    # Evaluate active students enrolled on or before target_month_end plus any student with valid receipts in target_month
    active_student_map = {stu.id: stu for stu, _, _ in active_students_rows}
    base_enrolled_ids: set[UUID] = {
        stu.id for stu, _, _ in active_students_rows if stu.enrollment_date <= target_month_end
    }

    for fh in active_monthly_heads:
        head_rcpt_sids = {
            sid for (sid, hid), rcpt_list in month_receipts_by_stu_head.items() if hid == fh.id and rcpt_list
        }
        evaluated_ids = base_enrolled_ids | head_rcpt_sids
        for sid in evaluated_ids:
            rcpts = month_receipts_by_stu_head.get((sid, fh.id), [])
            if rcpts:
                amt_due = rcpts[0].amount_due
            else:
                stu = active_student_map.get(sid)
                if stu is None:
                    continue
                if is_non_billing_month(non_billing_set, batch_id=stu.batch_id, fee_month=target_month):
                    continue
                if fh.is_system_default:
                    resolved_due = resolve_month_amount_due(
                        history_by_student.get(sid, []),
                        fee_month=target_month,
                        fallback_amount=stu.monthly_fee_amount,
                    )
                    if resolved_due is None:
                        continue
                    amt_due = resolved_due
                else:
                    ov = _resolve_enrolled_override_for_month(
                        overrides_by_stu_head.get((sid, fh.id), []), target_month
                    )
                    if ov is None:
                        continue
                    amt_due = ov.amount
            if fh.is_system_default and amt_due == Decimal("0.00"):
                continue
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

    # Breakdown of current month collected amount by fee head
    collected_by_head_totals: dict[UUID, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for r in month_receipts:
        hid = getattr(r, "fee_head_id", None)
        if hid is not None:
            collected_by_head_totals[hid] += r.amount_paid
    collected_by_head: list[DashboardCollectedByHeadItem] = []
    for hid, amt in collected_by_head_totals.items():
        fh = fh_map.get(hid)
        collected_by_head.append(
            DashboardCollectedByHeadItem(
                fee_head_id=hid,
                head_name=fh.head_name if fh is not None else "Tuition Fee",
                is_monthly=fh.is_monthly if fh is not None else True,
                total_collected=amt.quantize(Decimal("0.01")),
            )
        )

    # 4. Overdue students across current and prior unpaid months (from enrollment_date up to current_ist_month)
    assert actor.institute_id is not None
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

    receipts_by_stu_head_month: dict[tuple[UUID, UUID | None, str], list[FeeReceipt]] = defaultdict(list)
    for r in all_valid_receipts:
        r_head_id = (getattr(r, "fee_head_id", None) or default_tuition_id) if fh_map else None
        receipts_by_stu_head_month[(r.student_id, r_head_id, r.fee_month)].append(r)

    overdue_students: list[OverdueStudentItem] = []
    overdue_amount = Decimal("0.00")
    all_time_pending_amount = Decimal("0.00")
    for stu, batch_name, batch_ay in active_students_rows:
        stu_hist = history_by_student.get(stu.id, [])
        for m_str in iter_months_inclusive(stu.enrollment_date, current_ist_month):
            for fh in active_monthly_heads:
                rcpts = receipts_by_stu_head_month.get((stu.id, fh.id, m_str), [])
                if not rcpts and is_non_billing_month(
                    non_billing_set, batch_id=stu.batch_id, fee_month=m_str
                ):
                    continue
                if fh.is_system_default:
                    resolved_due = resolve_month_amount_due(
                        stu_hist, fee_month=m_str, fallback_amount=stu.monthly_fee_amount
                    )
                    if not rcpts and resolved_due is None:
                        continue
                    amt_due = (
                        rcpts[0].amount_due
                        if rcpts
                        else (resolved_due if resolved_due is not None else stu.monthly_fee_amount)
                    )
                    if fh.is_system_default and amt_due == Decimal("0.00"):
                        continue
                else:
                    ov = _resolve_enrolled_override_for_month(
                        overrides_by_stu_head.get((stu.id, fh.id), []), m_str
                    )
                    if not rcpts and ov is None:
                        continue
                    if rcpts:
                        amt_due = rcpts[0].amount_due
                    else:
                        assert ov is not None
                        amt_due = ov.amount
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
                        head_label = "" if fh.is_system_default else f" ({fh.head_name})"
                        msg = (
                            f"Dear {stu.parent_name}, fee reminder for {stu.full_name} "
                            f"({stu.student_code}) for {m_str}{head_label}: Pending amount is INR {bal:,.2f}. "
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
                            batch_academic_year=batch_ay,
                            fee_head_id=fh.id,
                            head_name=fh.head_name,
                            fee_head_name=fh.head_name,
                            is_monthly=fh.is_monthly,
                            academic_year=None,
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

    # 5. Non-monthly (One-Time / Term / Annual) remaining balances for target_month's June-May session
    active_non_monthly_heads = [
        fh for fh in fh_map.values() if not fh.is_monthly and fh.is_active
    ]
    if active_non_monthly_heads and active_students_rows:
        sess_start_m, sess_end_m, _, sess_end_date, _ = academic_session_bounds(target_month)
        nm_head_ids = [fh.id for fh in active_non_monthly_heads]
        nm_ov_rows = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.institute_id == actor.institute_id,
                    StudentFeeOverride.fee_head_id.in_(nm_head_ids),
                    StudentFeeOverride.effective_from <= sess_end_date,
                )
                .order_by(
                    StudentFeeOverride.effective_from.desc(),
                    StudentFeeOverride.created_at.desc(),
                )
            )
        ).scalars().all()
        nm_overrides: dict[tuple[UUID, UUID], list[StudentFeeOverride]] = defaultdict(list)
        for ov in nm_ov_rows:
            if isinstance(ov, StudentFeeOverride):
                nm_overrides[(ov.student_id, ov.fee_head_id)].append(ov)

        for stu, _, _ in active_students_rows:
            if stu.enrollment_date > sess_end_date:
                continue
            for fh in active_non_monthly_heads:
                sess_valid_rcpts = sorted(
                    [
                        r
                        for r in all_valid_receipts
                        if r.student_id == stu.id
                        and getattr(r, "fee_head_id", None) == fh.id
                        and sess_start_m <= r.fee_month <= sess_end_m
                    ],
                    key=lambda r: r.created_at,
                )
                expected_amt = resolve_non_monthly_session_due(
                    nm_overrides.get((stu.id, fh.id), []),
                    sess_valid_rcpts,
                    session_end_date=sess_end_date,
                    live_default_amount=None,
                )
                if expected_amt <= Decimal("0.00"):
                    continue
                covered = sum(
                    (
                        r.amount_paid
                        + (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
                        for r in sess_valid_rcpts
                    ),
                    Decimal("0.00"),
                )
                rem_nm = max(Decimal("0.00"), expected_amt - covered)
                if rem_nm > Decimal("0.00"):
                    all_time_pending_amount += rem_nm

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
            collected_by_head=collected_by_head,
        ),
        overdue_students=overdue_students,
        institute_upi_id=institute.upi_id if actor.role in ("admin", "operator") else None,
        overdue_amount=overdue_amount.quantize(Decimal("0.01")),
        all_time_pending_amount=all_time_pending_amount.quantize(Decimal("0.01")),
    )
