"""Monthly fee ledger and attendance report exports (XLSX, CSV, PDF) with formula neutralization."""

import csv
import io
from collections import defaultdict
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import status
from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import (
    format_display_date,
    format_fee_month,
    month_start_end,
    neutralize_formula,
)
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.student import Student
from app.models.student_fee_override import StudentFeeOverride
from app.services.fee_service import academic_session_bounds, resolve_non_monthly_session_due
from app.services.pdf_service import generate_table_report_pdf

CONTENT_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
    "pdf": "application/pdf",
}


def _to_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([neutralize_formula(h) for h in headers])
    for row in rows:
        writer.writerow([neutralize_formula(cell) for cell in row])
    return buf.getvalue().encode("utf-8")


def _to_xlsx_bytes(sheet_title: str, headers: list[str], rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]
    ws.append([neutralize_formula(h) for h in headers])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([neutralize_formula(cell) for cell in row])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def export_monthly_fee_ledger(
    db: AsyncSession,
    *,
    institute_id: UUID,
    fee_month: str,
    batch_id: UUID | None,
    fee_head_id: UUID | None = None,
    created_by: UUID | None = None,
    export_format: str,
) -> tuple[bytes, str, str]:
    """Export monthly financial fee ledger scoped to institute_id (API-029)."""
    if batch_id is not None:
        batch_exists = (
            await db.execute(
                select(Batch.id).where(Batch.id == batch_id, Batch.institute_id == institute_id)
            )
        ).scalar_one_or_none()
        if batch_exists is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Batch not found.",
                error_code="BATCH_NOT_FOUND",
            )

    conditions = [
        FeeReceipt.institute_id == institute_id,
        FeeReceipt.fee_month == fee_month,
    ]
    if batch_id is not None:
        conditions.append(FeeReceipt.batch_id == batch_id)
    if fee_head_id is not None:
        conditions.append(FeeReceipt.fee_head_id == fee_head_id)
    if created_by is not None:
        conditions.append(FeeReceipt.created_by == created_by)

    rows = (
        await db.execute(
            select(FeeReceipt, Student.student_code, Student.full_name, Batch.batch_name, FeeHead.is_monthly)
            .join(Student, FeeReceipt.student_id == Student.id)
            .join(Batch, FeeReceipt.batch_id == Batch.id)
            .outerjoin(FeeHead, FeeReceipt.fee_head_id == FeeHead.id)
            .where(*conditions)
            .order_by(FeeReceipt.payment_date.asc(), FeeReceipt.receipt_no.asc())
        )
    ).all()

    # Compute valid total paid + discount per (student, fee_head) in fee_month to report accurate month balance
    paid_by_student_head: dict[tuple[UUID, UUID | None], Decimal] = defaultdict(Decimal)
    discount_by_student_head: dict[tuple[UUID, UUID | None], Decimal] = defaultdict(Decimal)
    due_by_student_head: dict[tuple[UUID, UUID | None], Decimal] = {}
    for row in rows:
        rcpt = row[0]
        if rcpt.status != "Voided":
            key = (rcpt.student_id, getattr(rcpt, "fee_head_id", None))
            paid_by_student_head[key] += rcpt.amount_paid
            discount_by_student_head[key] += (
                getattr(rcpt, "discount_amount", Decimal("0.00")) or Decimal("0.00")
            )
            due_by_student_head.setdefault(key, rcpt.amount_due)

    # Pre-compute June-May session balances if any non-monthly receipts are present
    nm_balance_by_key: dict[tuple[UUID, UUID | None], Decimal] = {}
    nm_keys: set[tuple[UUID, UUID | None]] = set()
    for row in rows:
        rcpt = row[0]
        is_m = row[4] if len(row) == 5 else True
        if is_m is False:
            nm_keys.add((rcpt.student_id, getattr(rcpt, "fee_head_id", None)))

    if nm_keys:
        sess_start_m, sess_end_m, _, sess_end_date, _ = academic_session_bounds(fee_month)
        nm_stu_ids = list({sid for sid, _ in nm_keys})
        nm_head_ids = list({hid for _, hid in nm_keys if hid is not None})
        nm_ov_rows = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.institute_id == institute_id,
                    StudentFeeOverride.student_id.in_(nm_stu_ids),
                    StudentFeeOverride.fee_head_id.in_(nm_head_ids),
                    StudentFeeOverride.effective_from <= sess_end_date,
                )
                .order_by(
                    StudentFeeOverride.effective_from.desc(),
                    StudentFeeOverride.created_at.desc(),
                )
            )
        ).scalars().all()
        nm_ov_map: dict[tuple[UUID, UUID], list[StudentFeeOverride]] = defaultdict(list)
        for ov in nm_ov_rows:
            if isinstance(ov, StudentFeeOverride):
                nm_ov_map[(ov.student_id, ov.fee_head_id)].append(ov)

        nm_sess_rcpts = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.institute_id == institute_id,
                    FeeReceipt.student_id.in_(nm_stu_ids),
                    FeeReceipt.fee_head_id.in_(nm_head_ids),
                    FeeReceipt.fee_month >= sess_start_m,
                    FeeReceipt.fee_month <= sess_end_m,
                    FeeReceipt.status != "Voided",
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        nm_rcpt_map: dict[tuple[UUID, UUID | None], list[FeeReceipt]] = defaultdict(list)
        for sr in nm_sess_rcpts:
            nm_rcpt_map[(sr.student_id, getattr(sr, "fee_head_id", None))].append(sr)

        for sid, hid in nm_keys:
            s_rcpts = nm_rcpt_map.get((sid, hid), [])
            ovs = nm_ov_map.get((sid, hid), []) if hid is not None else []
            exp_amt = resolve_non_monthly_session_due(
                ovs,
                s_rcpts,
                session_end_date=sess_end_date,
                live_default_amount=None,
            )
            cov = sum(
                (
                    sr.amount_paid
                    + (getattr(sr, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
                    for sr in s_rcpts
                ),
                Decimal("0.00"),
            )
            nm_balance_by_key[(sid, hid)] = max(Decimal("0.00"), exp_amt - cov)

    headers = [
        "Receipt No",
        "Student ID",
        "Student Name",
        "Batch",
        "Fee Month",
        "Amount Due",
        "Amount Paid",
        "Balance",
        "Payment Mode",
        "Transaction Ref No",
        "Payment Date",
        "Status",
        "Void Reason",
        "Discount",
    ]
    data_rows: list[list[Any]] = []
    for row in rows:
        if len(row) == 5:
            rcpt, student_code, student_name, batch_name, is_monthly = row
        else:
            rcpt, student_code, student_name, batch_name = row
            is_monthly = True
        key = (rcpt.student_id, getattr(rcpt, "fee_head_id", None))
        amt_due = due_by_student_head.get(key, rcpt.amount_due)
        settled = paid_by_student_head.get(key, Decimal("0.00")) + discount_by_student_head.get(
            key, Decimal("0.00")
        )
        balance = (
            nm_balance_by_key.get(key, Decimal("0.00"))
            if is_monthly is False
            else max(Decimal("0.00"), amt_due - settled)
        )
        disc_amt = getattr(rcpt, "discount_amount", Decimal("0.00")) or Decimal("0.00")
        data_rows.append(
            [
                rcpt.receipt_no,
                student_code,
                student_name,
                batch_name,
                format_fee_month(rcpt.fee_month),
                float(rcpt.amount_due),
                float(rcpt.amount_paid),
                float(balance),
                rcpt.payment_mode,
                rcpt.transaction_ref_no or "",
                format_display_date(rcpt.payment_date),
                rcpt.status,
                rcpt.void_reason or "",
                float(disc_amt),
            ]
        )

    formatted_month = format_fee_month(fee_month)
    filename = f"fee_ledger_{fee_month}.{export_format}"
    content_type = CONTENT_TYPES[export_format]

    if export_format == "csv":
        content = _to_csv_bytes(headers, data_rows)
    elif export_format == "xlsx":
        content = _to_xlsx_bytes(f"Fee Ledger {formatted_month}", headers, data_rows)
    else:
        content = generate_table_report_pdf(
            title=f"Monthly Fee Collection Ledger — {formatted_month}",
            subtitle=f"Total Receipt Rows: {len(data_rows)}",
            headers=headers,
            rows=data_rows,
        )

    return content, content_type, filename


async def export_monthly_attendance_report(
    db: AsyncSession,
    *,
    institute_id: UUID,
    fee_month: str,
    batch_id: UUID | None,
    export_format: str,
) -> tuple[bytes, str, str]:
    """Export monthly attendance summary report scoped to institute_id (API-030)."""
    if batch_id is not None:
        batch_exists = (
            await db.execute(
                select(Batch.id).where(Batch.id == batch_id, Batch.institute_id == institute_id)
            )
        ).scalar_one_or_none()
        if batch_exists is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Batch not found.",
                error_code="BATCH_NOT_FOUND",
            )

    month_start, month_end = month_start_end(fee_month)

    att_conditions = [
        Attendance.institute_id == institute_id,
        Attendance.attendance_date >= month_start,
        Attendance.attendance_date <= month_end,
    ]
    if batch_id is not None:
        att_conditions.append(Attendance.batch_id == batch_id)

    att_rows = (
        await db.execute(select(Attendance).where(*att_conditions))
    ).scalars().all()

    counts_by_student: dict[UUID, dict[str, int]] = defaultdict(
        lambda: {"Present": 0, "Late": 0, "Absent": 0}
    )
    att_student_ids: set[UUID] = set()
    for att in att_rows:
        att_student_ids.add(att.student_id)
        counts_by_student[att.student_id][att.status] += 1

    stu_conditions = [
        Student.institute_id == institute_id,
        or_(
            (Student.status == "Active") & (Student.enrollment_date <= month_end),
            Student.id.in_(att_student_ids) if att_student_ids else Student.id.is_(None),
        ),
    ]
    if batch_id is not None:
        stu_conditions.append(Student.batch_id == batch_id)

    student_rows = (
        await db.execute(
            select(Student, Batch.batch_name)
            .join(Batch, Student.batch_id == Batch.id)
            .where(*stu_conditions)
            .order_by(Batch.batch_name.asc(), Student.student_code.asc())
        )
    ).all()

    # Pre-compute June-May session balances if any non-monthly receipts are present
    student_rows_end = None
    _ = student_rows_end

    headers = [
        "Student ID",
        "Student Name",
        "Batch",
        "Total Sessions",
        "Present Count",
        "Late Count",
        "Absent Count",
        "Attendance %",
    ]
    data_rows: list[list[Any]] = []
    for stu, batch_name in student_rows:
        c = counts_by_student[stu.id]
        present = c["Present"]
        late = c["Late"]
        absent = c["Absent"]
        total_sessions = present + late + absent
        pct = 0.0 if total_sessions == 0 else round((present + late) / total_sessions * 100, 2)
        data_rows.append(
            [
                stu.student_code,
                stu.full_name,
                batch_name,
                total_sessions,
                present,
                late,
                absent,
                pct,
            ]
        )

    formatted_month = format_fee_month(fee_month)
    filename = f"attendance_report_{fee_month}.{export_format}"
    content_type = CONTENT_TYPES[export_format]

    if export_format == "csv":
        content = _to_csv_bytes(headers, data_rows)
    elif export_format == "xlsx":
        content = _to_xlsx_bytes(f"Attendance {formatted_month}", headers, data_rows)
    else:
        content = generate_table_report_pdf(
            title=f"Monthly Attendance Summary — {formatted_month}",
            subtitle=f"Total Students: {len(data_rows)}",
            headers=headers,
            rows=data_rows,
        )

    return content, content_type, filename
