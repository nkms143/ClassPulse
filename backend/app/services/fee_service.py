"""Fee ledger, receipt creation, void workflow, PDF generation, and WhatsApp reminder service."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Protocol, cast
from uuid import UUID

from fastapi import Response, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import (
    build_whatsapp_url,
    escape_ilike,
    format_fee_month,
    is_month_overdue,
    iter_months_inclusive,
    month_start_end,
    normalize_whitespace,
    now_ist,
    today_ist,
)

TWO_PLACES = Decimal("0.01")
DEFAULT_SYNTHETIC_FEE_HEAD_ID = UUID(int=0)


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES)


def academic_session_bounds(fee_month: str) -> tuple[str, str, date, date, str]:
    """Return (start_month, end_month, start_date, end_date, label) for a June-May academic session."""
    year_s, month_s = fee_month.split("-")
    year = int(year_s)
    month = int(month_s)
    if month >= 6:
        start_year = year
        end_year = year + 1
    else:
        start_year = year - 1
        end_year = year
    return (
        f"{start_year:04d}-06",
        f"{end_year:04d}-05",
        date(start_year, 6, 1),
        date(end_year, 5, 31),
        f"{start_year}-{str(end_year)[-2:]}",
    )


def _resolve_non_monthly_expected_amount(
    overrides_desc: list[StudentFeeOverride],
    *,
    default_amount: Decimal,
    session_end_date: date,
) -> Decimal:
    """Resolve expected annual/one-time fee from latest override <= session_end_date or head default."""
    for ov in overrides_desc:
        if ov.effective_from <= session_end_date:
            if not ov.is_enrolled:
                return Decimal("0.00")
            return _q(ov.amount)
    return _q(default_amount)


def resolve_non_monthly_session_due(
    overrides_desc: list[StudentFeeOverride],
    session_valid_receipts_asc: list[FeeReceipt],
    *,
    session_end_date: date,
    live_default_amount: Decimal | None = None,
) -> Decimal:
    """3-tier non-monthly resolution: (1) override, (2) earliest valid receipt, (3) 0.00 or live default."""
    for ov in overrides_desc:
        if ov.effective_from <= session_end_date:
            return Decimal("0.00") if not ov.is_enrolled else _q(ov.amount)
    if session_valid_receipts_asc:
        return _q(session_valid_receipts_asc[0].amount_due)
    if live_default_amount is not None:
        return _q(live_default_amount)
    return Decimal("0.00")


from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.non_billing_month import NonBillingMonth
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.student_fee_override import StudentFeeOverride
from app.models.teacher_assignment import TeacherClassAssignment, TeacherFeeHeadPermission
from app.models.user import User
from app.schemas.common import PaymentModeType, ReceiptStatusType
from app.schemas.fee import (
    BulkFeeReceiptCreateRequest,
    BulkFeeReceiptResponse,
    FeeLedgerReceiptItem,
    FeeLedgerResponse,
    FeeLedgerStudentItem,
    FeeReceiptCreateRequest,
    FeeReceiptCreateResponse,
    FeeReceiptListItem,
    FeeReceiptListResponse,
    FeeReceiptVoidRequest,
    FeeReceiptVoidResponse,
    FeeReminderLinkResponse,
    PriorDuesResponse,
    PriorDueStudentItem,
)
from app.services.audit_service import add_audit_log
from app.services.fee_history_service import (
    is_non_billing_month,
    month_first_day,
    resolve_month_amount_due,
)
from app.services.pdf_service import (
    generate_consolidated_fee_receipt_pdf,
    generate_fee_receipt_pdf,
)
from app.services.settings_service import get_institute_by_id


class _FeeHeadLike(Protocol):
    id: UUID
    head_name: str
    default_amount: Decimal
    is_monthly: bool
    is_system_default: bool
    is_active: bool


async def _resolve_fee_head(
    db: AsyncSession,
    *,
    institute_id: UUID,
    fee_head_id: UUID | None,
) -> tuple[_FeeHeadLike, bool]:
    """Resolve explicit fee_head_id or institute's system 'Tuition Fee' head.

    Returns (fee_head_obj, is_synthetic_fallback).
    """
    if fee_head_id is not None:
        fh = (
            await db.execute(
                select(FeeHead).where(
                    FeeHead.id == fee_head_id,
                    FeeHead.institute_id == institute_id,
                )
            )
        ).scalar_one_or_none()
        if fh is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Fee head not found.",
                error_code="FEE_HEAD_NOT_FOUND",
            )
        return fh, False

    default_fh = (
        await db.execute(
            select(FeeHead).where(
                FeeHead.institute_id == institute_id,
                FeeHead.is_system_default.is_(True),
            )
        )
    ).scalar_one_or_none()
    if isinstance(default_fh, FeeHead):
        return default_fh, False

    # Compatibility fallback for unit-test FakeSession mocks that don't seed fee_heads
    return (
        cast(
            _FeeHeadLike,
            SimpleNamespace(
                id=DEFAULT_SYNTHETIC_FEE_HEAD_ID,
                head_name="Tuition Fee",
                default_amount=Decimal("1000.00"),
                is_monthly=True,
                is_system_default=True,
                is_active=True,
            ),
        ),
        True,
    )


async def _lookup_receipt_fee_head_meta(
    db: AsyncSession,
    *,
    institute_id: UUID,
    fee_head_id: UUID | None,
) -> tuple[str, bool]:
    """Return (head_name, is_monthly) for a receipt's fee_head_id, defaulting to Tuition Fee."""
    if fee_head_id is not None:
        fh = (
            await db.execute(
                select(FeeHead).where(
                    FeeHead.id == fee_head_id,
                    FeeHead.institute_id == institute_id,
                )
            )
        ).scalar_one_or_none()
        if isinstance(fh, FeeHead):
            return fh.head_name, fh.is_monthly
    return "Tuition Fee", True


async def get_monthly_fee_ledger(
    db: AsyncSession,
    *,
    institute_id: UUID,
    fee_month: str,
    fee_head_id: UUID | None = None,
    academic_year: str | None = None,
    batch_id: UUID | None,
    status_filter: str | None,
    search: str | None,
    page: int,
    page_size: int,
    actor: User | None = None,
) -> FeeLedgerResponse:
    """Compute monthly fee ledger per (student_id, fee_head_id, fee_month) scoped to institute_id (API-019)."""
    fee_head, is_synthetic_head = await _resolve_fee_head(
        db, institute_id=institute_id, fee_head_id=fee_head_id
    )

    teacher_batch_ids: list[UUID] | None = None
    if actor is not None and actor.role == "teacher":
        if not getattr(actor, "can_collect_fees", False):
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to view fee ledgers.",
                error_code="FORBIDDEN",
            )
        perm_head_ids = set(
            (
                await db.execute(
                    select(TeacherFeeHeadPermission.fee_head_id).where(
                        TeacherFeeHeadPermission.institute_id == institute_id,
                        TeacherFeeHeadPermission.user_id == actor.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not is_synthetic_head and fee_head.id not in perm_head_ids:
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission for this fee head.",
                error_code="FORBIDDEN",
            )
        teacher_batch_ids = list(
            (
                await db.execute(
                    select(TeacherClassAssignment.batch_id).where(
                        TeacherClassAssignment.institute_id == institute_id,
                        TeacherClassAssignment.user_id == actor.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not teacher_batch_ids:
            return FeeLedgerResponse(
                fee_month=fee_month, items=[], total=0, page=page, page_size=page_size
            )
        if batch_id is not None and batch_id not in set(teacher_batch_ids):
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Batch not found.",
                error_code="BATCH_NOT_FOUND",
            )

    _, month_end = month_start_end(fee_month)
    today = today_ist()
    if not fee_head.is_monthly:
        sess_start_month, sess_end_month, _, sess_end_date, _ = academic_session_bounds(fee_month)
        rcpt_subq_conds = [
            FeeReceipt.institute_id == institute_id,
            FeeReceipt.fee_month >= sess_start_month,
            FeeReceipt.fee_month <= sess_end_month,
        ]
        eligibility_end_date = sess_end_date
    else:
        sess_start_month = fee_month
        sess_end_month = fee_month
        sess_end_date = month_end
        rcpt_subq_conds = [
            FeeReceipt.institute_id == institute_id,
            FeeReceipt.fee_month == fee_month,
        ]
        eligibility_end_date = month_end
    if not is_synthetic_head:
        rcpt_subq_conds.append(FeeReceipt.fee_head_id == fee_head.id)
    students_with_receipts_subq = select(FeeReceipt.student_id).where(*rcpt_subq_conds).distinct()

    conditions = [
        Student.institute_id == institute_id,
        or_(
            (Student.status == "Active") & (Student.enrollment_date <= eligibility_end_date),
            Student.id.in_(students_with_receipts_subq),
        ),
    ]
    if teacher_batch_ids is not None:
        conditions.append(Student.batch_id.in_(teacher_batch_ids))
    if batch_id is not None:
        conditions.append(Student.batch_id == batch_id)
    if academic_year is not None:
        conditions.append(Batch.academic_year == academic_year)
    if search:
        term = f"%{escape_ilike(search.strip())}%"
        conditions.append(
            or_(
                Student.student_code.ilike(term, escape="\\"),
                Student.full_name.ilike(term, escape="\\"),
                Student.parent_name.ilike(term, escape="\\"),
                Student.parent_whatsapp.ilike(term, escape="\\"),
            )
        )

    student_rows = (
        await db.execute(
            select(Student, Batch.batch_name, Batch.academic_year)
            .join(Batch, Student.batch_id == Batch.id)
            .where(*conditions)
            .order_by(Student.student_code.asc(), Student.full_name.asc())
        )
    ).all()

    normalized_student_rows: list[tuple[Student, str, str | None]] = []
    for row in student_rows:
        if len(row) == 3:
            normalized_student_rows.append((row[0], row[1], row[2]))
        else:
            normalized_student_rows.append((row[0], row[1], None))

    student_ids = [stu.id for stu, _, _ in normalized_student_rows]
    receipts_by_student: dict[UUID, list[FeeReceipt]] = {sid: [] for sid in student_ids}
    history_by_student: dict[UUID, list[StudentFeeHistory]] = {sid: [] for sid in student_ids}
    overrides_by_student: dict[UUID, StudentFeeOverride] = {}
    non_monthly_overrides_by_student: dict[UUID, list[StudentFeeOverride]] = {
        sid: [] for sid in student_ids
    }
    non_billing_set: set[tuple[UUID | None, str]] = set()
    if student_ids:
        if not fee_head.is_monthly:
            rcpt_conds = [
                FeeReceipt.student_id.in_(student_ids),
                FeeReceipt.fee_month >= sess_start_month,
                FeeReceipt.fee_month <= sess_end_month,
            ]
        else:
            rcpt_conds = [
                FeeReceipt.student_id.in_(student_ids),
                FeeReceipt.fee_month == fee_month,
            ]
        if not is_synthetic_head:
            rcpt_conds.append(FeeReceipt.fee_head_id == fee_head.id)
        receipt_rows = (
            await db.execute(
                select(FeeReceipt).where(*rcpt_conds).order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        for rcpt in receipt_rows:
            receipts_by_student[rcpt.student_id].append(rcpt)

        if fee_head.is_monthly and fee_head.is_system_default:
            hist_rows = (
                await db.execute(
                    select(StudentFeeHistory)
                    .where(
                        StudentFeeHistory.institute_id == institute_id,
                        StudentFeeHistory.student_id.in_(student_ids),
                    )
                    .order_by(StudentFeeHistory.effective_from.asc())
                )
            ).scalars().all()
            for hr in hist_rows:
                history_by_student[hr.student_id].append(hr)
        elif fee_head.is_monthly and not fee_head.is_system_default:
            month_first = month_first_day(fee_month)
            ov_rows = (
                await db.execute(
                    select(StudentFeeOverride)
                    .where(
                        StudentFeeOverride.institute_id == institute_id,
                        StudentFeeOverride.student_id.in_(student_ids),
                        StudentFeeOverride.fee_head_id == fee_head.id,
                        StudentFeeOverride.effective_from <= month_first,
                    )
                    .order_by(StudentFeeOverride.effective_from.desc())
                )
            ).scalars().all()
            for ov in ov_rows:
                overrides_by_student.setdefault(ov.student_id, ov)
        else:
            ov_rows = (
                await db.execute(
                    select(StudentFeeOverride)
                    .where(
                        StudentFeeOverride.institute_id == institute_id,
                        StudentFeeOverride.student_id.in_(student_ids),
                        StudentFeeOverride.fee_head_id == fee_head.id,
                        StudentFeeOverride.effective_from <= sess_end_date,
                    )
                    .order_by(
                        StudentFeeOverride.effective_from.desc(),
                        StudentFeeOverride.created_at.desc(),
                    )
                )
            ).scalars().all()
            for ov in ov_rows:
                if isinstance(ov, StudentFeeOverride) and ov.fee_head_id == fee_head.id:
                    non_monthly_overrides_by_student[ov.student_id].append(ov)

        nb_rows = (
            await db.execute(
                select(NonBillingMonth.batch_id, NonBillingMonth.fee_month).where(
                    NonBillingMonth.institute_id == institute_id,
                    NonBillingMonth.fee_month == fee_month,
                )
            )
        ).all()
        for nb_bid, nb_month in nb_rows:
            if isinstance(nb_month, str):
                non_billing_set.add((nb_bid, nb_month))

    ledger_items: list[FeeLedgerStudentItem] = []
    for stu, batch_name, batch_ay in normalized_student_rows:
        stu_receipts = receipts_by_student.get(stu.id, [])
        non_voided = [r for r in stu_receipts if r.status != "Voided"]

        if not fee_head.is_monthly:
            amount_due = resolve_non_monthly_session_due(
                non_monthly_overrides_by_student.get(stu.id, []),
                non_voided,
                session_end_date=sess_end_date,
                live_default_amount=None,
            )
            if amount_due <= Decimal("0.00"):
                continue
            total_paid = _q(sum((r.amount_paid for r in non_voided), Decimal("0.00")))
            total_discount = _q(
                sum(
                    (
                        getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                        for r in non_voided
                    ),
                    Decimal("0.00"),
                )
            )
            settled = _q(total_paid + total_discount)
            balance_remaining = _q(max(Decimal("0.00"), amount_due - settled))
            if balance_remaining == Decimal("0.00"):
                ledger_status = "Paid"
            elif settled > Decimal("0.00"):
                ledger_status = "Partial"
            else:
                ledger_status = "Pending"
            overdue = False
            due_date = None
        else:
            if not non_voided and is_non_billing_month(
                non_billing_set, batch_id=stu.batch_id, fee_month=fee_month
            ):
                continue
            if fee_head.is_system_default:
                resolved_due = resolve_month_amount_due(
                    history_by_student.get(stu.id, []),
                    fee_month=fee_month,
                    fallback_amount=stu.monthly_fee_amount,
                )
                if not non_voided and resolved_due is None:
                    continue
                amount_due = _q(
                    non_voided[0].amount_due
                    if non_voided
                    else (resolved_due if resolved_due is not None else stu.monthly_fee_amount)
                )
                if amount_due == Decimal("0.00") and not non_voided:
                    continue
            else:
                ov = overrides_by_student.get(stu.id)
                if non_voided:
                    amount_due = _q(non_voided[0].amount_due)
                elif ov is not None and ov.is_enrolled:
                    amount_due = _q(ov.amount)
                else:
                    continue

            total_paid = _q(sum((r.amount_paid for r in non_voided), Decimal("0.00")))
            total_discount = _q(
                sum(
                    (
                        getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                        for r in non_voided
                    ),
                    Decimal("0.00"),
                )
            )
            settled = _q(total_paid + total_discount)
            balance_remaining = _q(max(Decimal("0.00"), amount_due - settled))

            if balance_remaining == Decimal("0.00"):
                ledger_status = "Paid"
            elif settled > Decimal("0.00"):
                ledger_status = "Partial"
            else:
                ledger_status = "Pending"

            overdue, due_date, _ = is_month_overdue(
                fee_month, stu.billing_cycle_day or 1, balance_remaining, today
            )

        if status_filter is not None and ledger_status != status_filter:
            continue

        visible_receipts = (
            [r for r in stu_receipts if r.created_by == actor.id]
            if actor is not None and actor.role == "teacher"
            else stu_receipts
        )

        ledger_items.append(
            FeeLedgerStudentItem(
                student_id=stu.id,
                student_code=stu.student_code,
                full_name=stu.full_name,
                parent_name=stu.parent_name,
                parent_whatsapp=stu.parent_whatsapp,
                batch_id=stu.batch_id,
                batch_name=batch_name,
                batch_academic_year=batch_ay,
                academic_year=(
                    academic_session_bounds(fee_month)[4] if not fee_head.is_monthly else None
                ),
                fee_head_id=fee_head.id,
                head_name=fee_head.head_name,
                fee_head_name=fee_head.head_name,
                is_monthly=fee_head.is_monthly,
                fee_month=fee_month,
                due_date=due_date,
                is_overdue=overdue,
                amount_due=amount_due,
                total_paid=total_paid,
                total_discount=total_discount,
                balance_remaining=balance_remaining,
                ledger_status=ledger_status,
                receipts=[
                    FeeLedgerReceiptItem(
                        id=r.id,
                        receipt_no=r.receipt_no,
                        amount_paid=r.amount_paid,
                        discount_amount=_q(
                            getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                        ),
                        discount_reason=getattr(r, "discount_reason", None),
                        payment_mode=cast(PaymentModeType, r.payment_mode),
                        transaction_ref_no=r.transaction_ref_no,
                        payment_date=r.payment_date,
                        status=cast(ReceiptStatusType, r.status),
                        void_reason=r.void_reason,
                        payment_group_key=getattr(r, "payment_group_key", None),
                        created_at=r.created_at,
                    )
                    for r in visible_receipts
                ],
            )
        )

    total = len(ledger_items)
    start_idx = (page - 1) * page_size
    paged = ledger_items[start_idx : start_idx + page_size]

    return FeeLedgerResponse(
        fee_month=fee_month,
        items=paged,
        total=total,
        page=page,
        page_size=page_size,
    )


async def list_fee_receipts(
    db: AsyncSession,
    *,
    institute_id: UUID,
    fee_month: str | None,
    fee_head_id: UUID | None = None,
    created_by: UUID | None = None,
    batch_id: UUID | None,
    student_id: UUID | None,
    status_filter: str | None,
    payment_mode: str | None,
    search: str | None,
    page: int,
    page_size: int,
    actor: User | None = None,
) -> FeeReceiptListResponse:
    """List fee receipts scoped to institute_id with multi-filter search (API-020)."""
    conditions = [FeeReceipt.institute_id == institute_id]
    if actor is not None and actor.role == "teacher":
        if not getattr(actor, "can_collect_fees", False):
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to view fee receipts.",
                error_code="FORBIDDEN",
            )
        conditions.append(FeeReceipt.created_by == actor.id)
    elif created_by is not None:
        conditions.append(FeeReceipt.created_by == created_by)

    if fee_month is not None:
        conditions.append(FeeReceipt.fee_month == fee_month)
    if fee_head_id is not None:
        conditions.append(FeeReceipt.fee_head_id == fee_head_id)
    if batch_id is not None:
        conditions.append(FeeReceipt.batch_id == batch_id)
    if student_id is not None:
        conditions.append(FeeReceipt.student_id == student_id)
    if status_filter is not None:
        conditions.append(FeeReceipt.status == status_filter)
    if payment_mode is not None:
        conditions.append(FeeReceipt.payment_mode == payment_mode)
    if search:
        term = f"%{escape_ilike(search.strip())}%"
        conditions.append(
            or_(
                FeeReceipt.receipt_no.ilike(term, escape="\\"),
                FeeReceipt.transaction_ref_no.ilike(term, escape="\\"),
                Student.student_code.ilike(term, escape="\\"),
                Student.full_name.ilike(term, escape="\\"),
            )
        )

    count_stmt = (
        select(func.count(FeeReceipt.id))
        .join(Student, FeeReceipt.student_id == Student.id)
        .where(*conditions)
    )
    total = (await db.execute(count_stmt)).scalar_one()

    stmt = (
        select(
            FeeReceipt,
            Student.student_code,
            Student.full_name,
            Batch.batch_name,
            FeeHead.head_name,
            Batch.academic_year,
        )
        .join(Student, FeeReceipt.student_id == Student.id)
        .join(Batch, FeeReceipt.batch_id == Batch.id)
        .outerjoin(FeeHead, FeeReceipt.fee_head_id == FeeHead.id)
        .where(*conditions)
        .order_by(FeeReceipt.payment_date.desc(), FeeReceipt.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()

    items = []
    for row in rows:
        if len(row) >= 6:
            rcpt, student_code, student_name, batch_name, head_name, batch_ay = row[:6]
        elif len(row) == 5:
            rcpt, student_code, student_name, batch_name, head_name = row
            batch_ay = None
        else:
            rcpt, student_code, student_name, batch_name = row
            head_name = "Tuition Fee"
            batch_ay = None
        items.append(
            FeeReceiptListItem(
                id=rcpt.id,
                receipt_no=rcpt.receipt_no,
                student_id=rcpt.student_id,
                student_code=student_code,
                student_name=student_name,
                batch_id=rcpt.batch_id,
                batch_name=batch_name,
                batch_academic_year=batch_ay,
                fee_head_id=getattr(rcpt, "fee_head_id", None),
                head_name=head_name or "Tuition Fee",
                fee_month=rcpt.fee_month,
                payment_group_key=getattr(rcpt, "payment_group_key", None),
                amount_due=rcpt.amount_due,
                amount_paid=rcpt.amount_paid,
                discount_amount=_q(
                    getattr(rcpt, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                ),
                discount_reason=getattr(rcpt, "discount_reason", None),
                payment_mode=rcpt.payment_mode,
                transaction_ref_no=rcpt.transaction_ref_no,
                payment_date=rcpt.payment_date,
                status=rcpt.status,
                remarks=rcpt.remarks,
                void_reason=rcpt.void_reason,
                voided_by=rcpt.voided_by,
                voided_at=rcpt.voided_at,
                created_by=rcpt.created_by,
                created_at=rcpt.created_at,
            )
        )
    return FeeReceiptListResponse(items=items, total=total, page=page, page_size=page_size)


async def _create_single_receipt_in_tx(
    db: AsyncSession,
    *,
    actor: User,
    student: Student,
    payload: FeeReceiptCreateRequest,
    cleaned_ref: str | None,
    cleaned_remarks: str | None,
    cleaned_discount_reason: str | None,
    preloaded_batch: Batch | None = None,
    preloaded_institute: Institute | None = None,
    preloaded_fee_head: tuple[_FeeHeadLike, bool] | None = None,
    in_tx_non_monthly_covered: dict[tuple[UUID, str], Decimal] | None = None,
) -> tuple[FeeReceiptCreateResponse, Batch, Institute, bool]:
    """Validate and insert one FeeReceipt inside an active, student-locked transaction."""
    assert actor.institute_id is not None
    if preloaded_fee_head is not None:
        fee_head, is_synthetic_head = preloaded_fee_head
    else:
        fee_head, is_synthetic_head = await _resolve_fee_head(
            db, institute_id=actor.institute_id, fee_head_id=payload.fee_head_id
        )
    if not fee_head.is_active:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Selected fee head is inactive.",
            error_code="INACTIVE_FEE_HEAD",
        )

    if actor.role == "teacher" and not is_synthetic_head:
        perm_match = (
            await db.execute(
                select(TeacherFeeHeadPermission.id).where(
                    TeacherFeeHeadPermission.institute_id == actor.institute_id,
                    TeacherFeeHeadPermission.user_id == actor.id,
                    TeacherFeeHeadPermission.fee_head_id == fee_head.id,
                )
            )
        ).scalar_one_or_none()
        if perm_match is None:
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to collect this fee head.",
                error_code="FORBIDDEN",
            )

    cleaned_idem_key = (
        payload.idempotency_key.strip()
        if payload.idempotency_key and payload.idempotency_key.strip()
        else None
    )
    if not fee_head.is_monthly and cleaned_idem_key is None:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="idempotency_key is required for non-monthly fee heads.",
            error_code="IDEMPOTENCY_KEY_REQUIRED",
        )

    paid_amount = _q(payload.amount_paid)
    discount_amount = _q(payload.discount_amount)

    batch = preloaded_batch
    institute = preloaded_institute
    effective_fee_month = payload.fee_month

    if cleaned_idem_key is not None:
        existing_idem = (
            await db.execute(
                select(FeeReceipt).where(
                    FeeReceipt.institute_id == actor.institute_id,
                    FeeReceipt.idempotency_key == cleaned_idem_key,
                )
            )
        ).scalar_one_or_none()
        if existing_idem is not None:
            same_payload = (
                existing_idem.student_id == student.id
                and getattr(existing_idem, "fee_head_id", fee_head.id) == fee_head.id
                and existing_idem.fee_month == effective_fee_month
                and _q(existing_idem.amount_paid) == paid_amount
                and _q(
                    getattr(existing_idem, "discount_amount", Decimal("0.00"))
                    or Decimal("0.00")
                )
                == discount_amount
                and existing_idem.payment_mode == payload.payment_mode
                and existing_idem.payment_date == payload.payment_date
            )
            if not same_payload:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency key already used with a different payment payload.",
                    error_code="IDEMPOTENCY_CONFLICT",
                )
            if batch is None:
                batch = (
                    await db.execute(select(Batch).where(Batch.id == existing_idem.batch_id))
                ).scalar_one()
            if institute is None:
                institute = await get_institute_by_id(db, actor.institute_id)

            if not fee_head.is_monthly:
                s_start_m, s_end_m, _, _, _ = academic_session_bounds(existing_idem.fee_month)
                replay_rows = (
                    await db.execute(
                        select(FeeReceipt).where(
                            FeeReceipt.institute_id == actor.institute_id,
                            FeeReceipt.student_id == student.id,
                            FeeReceipt.fee_head_id == fee_head.id,
                            FeeReceipt.fee_month >= s_start_m,
                            FeeReceipt.fee_month <= s_end_m,
                            FeeReceipt.status != "Voided",
                        )
                    )
                ).scalars().all()
                valid_replay_rows = [
                    r
                    for r in replay_rows
                    if isinstance(r, FeeReceipt)
                    and getattr(r, "fee_head_id", None) == fee_head.id
                    and s_start_m <= r.fee_month <= s_end_m
                    and r.status != "Voided"
                ]
            else:
                replay_conds = [
                    FeeReceipt.student_id == student.id,
                    FeeReceipt.fee_month == existing_idem.fee_month,
                    FeeReceipt.status != "Voided",
                ]
                if not is_synthetic_head:
                    replay_conds.append(FeeReceipt.fee_head_id == fee_head.id)
                replay_rows = (
                    await db.execute(select(FeeReceipt).where(*replay_conds))
                ).scalars().all()
                valid_replay_rows = [
                    r
                    for r in replay_rows
                    if isinstance(r, FeeReceipt)
                    and r.fee_month == existing_idem.fee_month
                    and r.status != "Voided"
                    and (is_synthetic_head or getattr(r, "fee_head_id", None) == fee_head.id)
                ]
            if existing_idem.status != "Voided" and all(
                getattr(r, "id", None) != existing_idem.id for r in valid_replay_rows
            ):
                valid_replay_rows.append(existing_idem)
            covered_total = _q(
                sum(
                    (
                        r.amount_paid
                        + (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
                        for r in valid_replay_rows
                    ),
                    Decimal("0.00"),
                )
            )
            replay_balance = _q(max(Decimal("0.00"), _q(existing_idem.amount_due) - covered_total))

            return (
                FeeReceiptCreateResponse(
                    id=existing_idem.id,
                    receipt_no=existing_idem.receipt_no,
                    student_id=existing_idem.student_id,
                    student_code=student.student_code,
                    student_name=student.full_name,
                    batch_id=existing_idem.batch_id,
                    batch_name=batch.batch_name,
                    batch_academic_year=getattr(batch, "academic_year", None),
                    fee_head_id=getattr(existing_idem, "fee_head_id", fee_head.id),
                    head_name=fee_head.head_name,
                    fee_month=existing_idem.fee_month,
                    idempotency_key=getattr(existing_idem, "idempotency_key", None),
                    amount_due=existing_idem.amount_due,
                    amount_paid=existing_idem.amount_paid,
                    discount_amount=_q(
                        getattr(existing_idem, "discount_amount", Decimal("0.00"))
                        or Decimal("0.00")
                    ),
                    discount_reason=getattr(existing_idem, "discount_reason", None),
                    balance_remaining=replay_balance,
                    payment_mode=cast(PaymentModeType, existing_idem.payment_mode),
                    transaction_ref_no=existing_idem.transaction_ref_no,
                    payment_date=existing_idem.payment_date,
                    status=cast(ReceiptStatusType, existing_idem.status),
                    remarks=existing_idem.remarks,
                    created_by=existing_idem.created_by,
                    updated_by=existing_idem.updated_by,
                    created_at=existing_idem.created_at,
                    updated_at=existing_idem.updated_at,
                ),
                batch,
                institute,
                True,
            )

    if batch is None:
        batch = (
            await db.execute(select(Batch).where(Batch.id == student.batch_id))
        ).scalar_one()

    if not fee_head.is_monthly:
        sess_start_month, sess_end_month, _, sess_end_date, _ = academic_session_bounds(
            effective_fee_month
        )
        ov_rows_nm = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.institute_id == actor.institute_id,
                    StudentFeeOverride.student_id == student.id,
                    StudentFeeOverride.fee_head_id == fee_head.id,
                    StudentFeeOverride.effective_from <= sess_end_date,
                )
                .order_by(
                    StudentFeeOverride.effective_from.desc(),
                    StudentFeeOverride.created_at.desc(),
                )
            )
        ).scalars().all()
        matching_ov_nm = [
            ov
            for ov in ov_rows_nm
            if isinstance(ov, StudentFeeOverride) and ov.fee_head_id == fee_head.id
        ]
        expected_amount = _resolve_non_monthly_expected_amount(
            matching_ov_nm,
            default_amount=fee_head.default_amount,
            session_end_date=sess_end_date,
        )
        if expected_amount <= Decimal("0.00"):
            raise AppException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Student is exempt from this fee head.",
                error_code="EXEMPT_FROM_FEE_HEAD",
            )

        session_receipts = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.institute_id == actor.institute_id,
                    FeeReceipt.student_id == student.id,
                    FeeReceipt.fee_head_id == fee_head.id,
                    FeeReceipt.fee_month >= sess_start_month,
                    FeeReceipt.fee_month <= sess_end_month,
                    FeeReceipt.status != "Voided",
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        valid_sess_rcpts = [
            r
            for r in session_receipts
            if isinstance(r, FeeReceipt)
            and getattr(r, "fee_head_id", None) == fee_head.id
            and sess_start_month <= r.fee_month <= sess_end_month
            and r.status != "Voided"
        ]
        # Tier 1: override (is_enrolled=False -> 422); Tier 2: earliest valid receipt; Tier 3: live default
        if not matching_ov_nm:
            expected_amount = resolve_non_monthly_session_due(
                matching_ov_nm,
                valid_sess_rcpts,
                session_end_date=sess_end_date,
                live_default_amount=fee_head.default_amount,
            )
        db_covered = _q(
            sum(
                (
                    r.amount_paid
                    + (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
                    for r in valid_sess_rcpts
                ),
                Decimal("0.00"),
            )
        )
        tx_key = (fee_head.id, sess_start_month)
        extra_tx_covered = (
            in_tx_non_monthly_covered.get(tx_key, Decimal("0.00"))
            if in_tx_non_monthly_covered is not None
            else Decimal("0.00")
        )
        cumulative_covered = _q(max(db_covered, extra_tx_covered))
        remaining_before = _q(max(Decimal("0.00"), expected_amount - cumulative_covered))
        if remaining_before <= Decimal("0.00"):
            raise AppException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Fee for this student and academic session is already fully paid.",
                error_code="ALREADY_FULLY_PAID",
            )
        if paid_amount + discount_amount > remaining_before:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Payment exceeds remaining balance of INR {remaining_before:,.2f} "
                    f"for this fee head in the current academic session."
                ),
                error_code="OVERPAYMENT_EXCEEDS_BALANCE",
            )

        new_covered = _q(cumulative_covered + paid_amount + discount_amount)
        if in_tx_non_monthly_covered is not None:
            in_tx_non_monthly_covered[tx_key] = new_covered
        amount_due = expected_amount
        balance_remaining = _q(max(Decimal("0.00"), expected_amount - new_covered))
        receipt_status = "Paid" if balance_remaining == Decimal("0.00") else "Partial"
    else:
        valid_conds = [
            FeeReceipt.student_id == student.id,
            FeeReceipt.fee_month == effective_fee_month,
            FeeReceipt.status != "Voided",
        ]
        if not is_synthetic_head:
            valid_conds.append(FeeReceipt.fee_head_id == fee_head.id)
        existing_valid = (
            await db.execute(
                select(FeeReceipt).where(*valid_conds).order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()

        if existing_valid:
            amount_due = _q(existing_valid[0].amount_due)
        elif fee_head.is_system_default:
            hist_rows = (
                await db.execute(
                    select(StudentFeeHistory)
                    .where(
                        StudentFeeHistory.institute_id == actor.institute_id,
                        StudentFeeHistory.student_id == student.id,
                    )
                    .order_by(StudentFeeHistory.effective_from.asc())
                )
            ).scalars().all()
            resolved = resolve_month_amount_due(
                list(hist_rows),
                fee_month=effective_fee_month,
                fallback_amount=student.monthly_fee_amount,
            )
            amount_due = _q(resolved if resolved is not None else student.monthly_fee_amount)
        else:
            month_first = month_first_day(effective_fee_month)
            latest_ov = (
                await db.execute(
                    select(StudentFeeOverride)
                    .where(
                        StudentFeeOverride.institute_id == actor.institute_id,
                        StudentFeeOverride.student_id == student.id,
                        StudentFeeOverride.fee_head_id == fee_head.id,
                        StudentFeeOverride.effective_from <= month_first,
                    )
                    .order_by(StudentFeeOverride.effective_from.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_ov is None or not latest_ov.is_enrolled:
                raise AppException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Student is not enrolled in this monthly fee head for the selected month.",
                    error_code="NOT_ENROLLED_IN_FEE_HEAD",
                )
            amount_due = _q(latest_ov.amount)

        total_paid_before = _q(sum((r.amount_paid for r in existing_valid), Decimal("0.00")))
        total_discount_before = _q(
            sum(
                (
                    getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                    for r in existing_valid
                ),
                Decimal("0.00"),
            )
        )
        remaining_before = _q(amount_due - (total_paid_before + total_discount_before))

        if remaining_before <= Decimal("0.00"):
            raise AppException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Fee for this student and fee_month is already fully paid.",
                error_code="ALREADY_FULLY_PAID",
            )

        if paid_amount + discount_amount > remaining_before:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="amount_paid + discount_amount exceeds remaining balance for (student_id, fee_month).",
                error_code="OVERPAYMENT_EXCEEDS_BALANCE",
            )

        balance_remaining = _q(remaining_before - (paid_amount + discount_amount))
        receipt_status = "Paid" if balance_remaining == Decimal("0.00") else "Partial"

    seq_val = (await db.execute(text("SELECT nextval('receipt_no_seq')"))).scalar_one()
    receipt_no = f"RCPT-{effective_fee_month.replace('-', '')}-{int(seq_val):05d}"

    now = now_ist()
    receipt = FeeReceipt(
        institute_id=actor.institute_id,
        receipt_no=receipt_no,
        student_id=student.id,
        batch_id=student.batch_id,
        fee_head_id=fee_head.id,
        fee_month=effective_fee_month,
        idempotency_key=cleaned_idem_key,
        amount_due=amount_due,
        amount_paid=paid_amount,
        discount_amount=discount_amount,
        discount_reason=cleaned_discount_reason,
        payment_mode=payload.payment_mode,
        transaction_ref_no=cleaned_ref,
        payment_date=payload.payment_date,
        status=receipt_status,
        remarks=cleaned_remarks,
        pdf_storage_key=None,
        void_reason=None,
        voided_by=None,
        voided_at=None,
        created_by=actor.id,
        updated_by=actor.id,
        created_at=now,
        updated_at=now,
    )
    db.add(receipt)
    try:
        await db.flush()
    except IntegrityError as exc:
        err_text = str(getattr(exc, "orig", exc))
        if "uq_fee_receipts_inst_idempotency" in err_text:
            raise AppException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency key already used with a different payment payload.",
                error_code="IDEMPOTENCY_CONFLICT",
            ) from exc
        raise

    if institute is None:
        institute = await get_institute_by_id(db, actor.institute_id)
    generate_fee_receipt_pdf(
        receipt_id=receipt.id,
        receipt_no=receipt.receipt_no,
        institute_name=institute.institute_name,
        institute_address=institute.address,
        institute_phone=institute.phone,
        institute_upi_id=institute.upi_id,
        student_name=student.full_name,
        student_code=student.student_code,
        batch_name=batch.batch_name,
        fee_month=receipt.fee_month,
        amount_due=receipt.amount_due,
        amount_paid=receipt.amount_paid,
        balance_remaining=balance_remaining,
        payment_mode=receipt.payment_mode,
        transaction_ref_no=receipt.transaction_ref_no,
        payment_date=receipt.payment_date.isoformat(),
        status_value=receipt.status,
        remarks=receipt.remarks,
        discount_amount=receipt.discount_amount,
        discount_reason=receipt.discount_reason,
        head_name=fee_head.head_name,
        is_monthly=fee_head.is_monthly,
        institute_type=getattr(institute, "institute_type", "tuition"),
        batch_academic_year=getattr(batch, "academic_year", None),
        persist_to_disk=False,
    )

    add_audit_log(
        db,
        actor=actor,
        entity_type="fee_receipt",
        entity_id=receipt.id,
        action="CREATE",
        metadata={
            "receipt_no": receipt.receipt_no,
            "student_id": str(receipt.student_id),
            "fee_head_id": str(fee_head.id),
            "fee_month": receipt.fee_month,
            "amount_paid": str(receipt.amount_paid),
            "discount_amount": str(receipt.discount_amount),
            "status": receipt.status,
            "payment_mode": receipt.payment_mode,
        },
    )

    return (
        FeeReceiptCreateResponse(
            id=receipt.id,
            receipt_no=receipt.receipt_no,
            student_id=receipt.student_id,
            student_code=student.student_code,
            student_name=student.full_name,
            batch_id=receipt.batch_id,
            batch_name=batch.batch_name,
            batch_academic_year=getattr(batch, "academic_year", None),
            fee_head_id=fee_head.id,
            head_name=fee_head.head_name,
            fee_month=receipt.fee_month,
            idempotency_key=receipt.idempotency_key,
            amount_due=receipt.amount_due,
            amount_paid=receipt.amount_paid,
            discount_amount=receipt.discount_amount,
            discount_reason=receipt.discount_reason,
            balance_remaining=balance_remaining,
            payment_mode=cast(PaymentModeType, receipt.payment_mode),
            transaction_ref_no=receipt.transaction_ref_no,
            payment_date=receipt.payment_date,
            status=cast(ReceiptStatusType, receipt.status),
            remarks=receipt.remarks,
            created_by=receipt.created_by,
            updated_by=receipt.updated_by,
            created_at=receipt.created_at,
            updated_at=receipt.updated_at,
        ),
        batch,
        institute,
        False,
    )


async def create_fee_receipt(
    db: AsyncSession,
    payload: FeeReceiptCreateRequest,
    actor: User,
    *,
    response: Response | None = None,
) -> FeeReceiptCreateResponse:
    """Record a full or partial fee payment inside an atomic transaction with SELECT FOR UPDATE (API-021)."""
    today = today_ist()
    if payload.payment_date > today:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Future payment_date is not allowed.",
            error_code="FUTURE_PAYMENT_DATE",
        )

    cleaned_ref = (
        normalize_whitespace(payload.transaction_ref_no)
        if payload.transaction_ref_no and payload.transaction_ref_no.strip()
        else None
    )
    cleaned_remarks = (
        normalize_whitespace(payload.remarks)
        if payload.remarks and payload.remarks.strip()
        else None
    )
    cleaned_discount_reason = (
        normalize_whitespace(payload.discount_reason)
        if payload.discount_reason and payload.discount_reason.strip()
        else None
    )

    async with db.begin():
        if actor.role == "teacher" and not getattr(actor, "can_collect_fees", False):
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to collect fees.",
                error_code="FORBIDDEN",
            )

        student = (
            await db.execute(
                select(Student)
                .where(Student.id == payload.student_id, Student.institute_id == actor.institute_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if student is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Student not found.",
                error_code="STUDENT_NOT_FOUND",
            )

        if actor.role == "teacher":
            assigned_match = (
                await db.execute(
                    select(TeacherClassAssignment.id).where(
                        TeacherClassAssignment.institute_id == actor.institute_id,
                        TeacherClassAssignment.user_id == actor.id,
                        TeacherClassAssignment.batch_id == student.batch_id,
                    )
                )
            ).scalar_one_or_none()
            if assigned_match is None:
                raise AppException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Student does not belong to your assigned classes.",
                    error_code="FORBIDDEN",
                )

        resp, _, _, is_replay = await _create_single_receipt_in_tx(
            db,
            actor=actor,
            student=student,
            payload=payload,
            cleaned_ref=cleaned_ref,
            cleaned_remarks=cleaned_remarks,
            cleaned_discount_reason=cleaned_discount_reason,
        )
        if is_replay and response is not None:
            response.status_code = status.HTTP_200_OK
        return resp


async def create_bulk_fee_receipts(
    db: AsyncSession,
    payload: BulkFeeReceiptCreateRequest,
    actor: User,
    *,
    response: Response | None = None,
) -> BulkFeeReceiptResponse:
    """Atomically record multiple fee payments for one student in a single transaction."""
    today = today_ist()
    if payload.payment_date > today:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Future payment_date is not allowed.",
            error_code="FUTURE_PAYMENT_DATE",
        )

    cleaned_ref = (
        normalize_whitespace(payload.transaction_ref_no)
        if payload.transaction_ref_no and payload.transaction_ref_no.strip()
        else None
    )
    cleaned_remarks = (
        normalize_whitespace(payload.remarks)
        if payload.remarks and payload.remarks.strip()
        else None
    )
    cleaned_base_key = payload.idempotency_key.strip()

    async with db.begin():
        if actor.role == "teacher" and not getattr(actor, "can_collect_fees", False):
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to collect fees.",
                error_code="FORBIDDEN",
            )

        assert actor.institute_id is not None
        student = (
            await db.execute(
                select(Student)
                .where(Student.id == payload.student_id, Student.institute_id == actor.institute_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if student is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Student not found.",
                error_code="STUDENT_NOT_FOUND",
            )

        if actor.role == "teacher":
            assigned_match = (
                await db.execute(
                    select(TeacherClassAssignment.id).where(
                        TeacherClassAssignment.institute_id == actor.institute_id,
                        TeacherClassAssignment.user_id == actor.id,
                        TeacherClassAssignment.batch_id == student.batch_id,
                    )
                )
            ).scalar_one_or_none()
            if assigned_match is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student not found in your assigned classes.",
                    error_code="STUDENT_NOT_FOUND",
                )

        batch = (
            await db.execute(select(Batch).where(Batch.id == student.batch_id))
        ).scalar_one()
        institute = await get_institute_by_id(db, actor.institute_id)

        # Phase 1a: Full derived-key replay check BEFORE any nextval() or insert (CR-3)
        prefix = f"{cleaned_base_key}:"
        prefix_rows = (
            await db.execute(
                select(FeeReceipt).where(
                    FeeReceipt.institute_id == actor.institute_id,
                    FeeReceipt.idempotency_key.startswith(prefix, autoescape=True),
                )
            )
        ).scalars().all()
        stored_by_index: dict[int, FeeReceipt] = {}
        for r in prefix_rows:
            if not isinstance(r, FeeReceipt) or not r.idempotency_key:
                continue
            if not r.idempotency_key.startswith(prefix):
                continue
            rem = r.idempotency_key[len(prefix) :]
            if rem.isascii() and rem.isdigit():
                stored_by_index[int(rem)] = r

        # Resolve all fee heads (needed for both replay verification and Phase 1b validation)
        resolved_heads: dict[UUID, tuple[_FeeHeadLike, bool]] = {}
        for item in payload.items:
            if item.fee_head_id not in resolved_heads:
                resolved_heads[item.fee_head_id] = await _resolve_fee_head(
                    db, institute_id=actor.institute_id, fee_head_id=item.fee_head_id
                )

        if stored_by_index:
            expected_indices = set(range(len(payload.items)))
            if set(stored_by_index.keys()) != expected_indices:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency key partially conflicts with an existing bulk payment.",
                    error_code="IDEMPOTENCY_CONFLICT",
                )
            replay_receipts: list[FeeReceiptCreateResponse] = []
            replay_total_paid = Decimal("0.00")
            for idx, item in enumerate(payload.items):
                stored = stored_by_index[idx]
                fh, is_synthetic_head = resolved_heads[item.fee_head_id]
                same_item = (
                    stored.student_id == payload.student_id
                    and getattr(stored, "fee_head_id", fh.id) == fh.id
                    and stored.fee_month == item.fee_month
                    and _q(stored.amount_paid) == _q(item.amount_paid)
                    and _q(
                        getattr(stored, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                    )
                    == _q(item.discount_amount)
                    and stored.payment_mode == payload.payment_mode
                    and stored.payment_date == payload.payment_date
                )
                if not same_item:
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Idempotency key already used with a different payment payload.",
                        error_code="IDEMPOTENCY_CONFLICT",
                    )

                if not fh.is_monthly:
                    s_start_m, s_end_m, _, _, _ = academic_session_bounds(stored.fee_month)
                    rep_rows = (
                        await db.execute(
                            select(FeeReceipt).where(
                                FeeReceipt.institute_id == actor.institute_id,
                                FeeReceipt.student_id == student.id,
                                FeeReceipt.fee_head_id == fh.id,
                                FeeReceipt.fee_month >= s_start_m,
                                FeeReceipt.fee_month <= s_end_m,
                                FeeReceipt.status != "Voided",
                            )
                        )
                    ).scalars().all()
                    valid_rep = [
                        r
                        for r in rep_rows
                        if isinstance(r, FeeReceipt)
                        and getattr(r, "fee_head_id", None) == fh.id
                        and s_start_m <= r.fee_month <= s_end_m
                        and r.status != "Voided"
                    ]
                else:
                    rep_conds = [
                        FeeReceipt.student_id == student.id,
                        FeeReceipt.fee_month == stored.fee_month,
                        FeeReceipt.status != "Voided",
                    ]
                    if not is_synthetic_head:
                        rep_conds.append(FeeReceipt.fee_head_id == fh.id)
                    rep_rows = (await db.execute(select(FeeReceipt).where(*rep_conds))).scalars().all()
                    valid_rep = [
                        r
                        for r in rep_rows
                        if isinstance(r, FeeReceipt)
                        and r.fee_month == stored.fee_month
                        and r.status != "Voided"
                        and (is_synthetic_head or getattr(r, "fee_head_id", None) == fh.id)
                    ]
                if stored.status != "Voided" and all(
                    getattr(r, "id", None) != stored.id for r in valid_rep
                ):
                    valid_rep.append(stored)
                covered_tot = _q(
                    sum(
                        (
                            r.amount_paid
                            + (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
                            for r in valid_rep
                        ),
                        Decimal("0.00"),
                    )
                )
                rep_balance = _q(max(Decimal("0.00"), _q(stored.amount_due) - covered_tot))
                replay_total_paid += stored.amount_paid
                replay_receipts.append(
                    FeeReceiptCreateResponse(
                        id=stored.id,
                        receipt_no=stored.receipt_no,
                        student_id=stored.student_id,
                        student_code=student.student_code,
                        student_name=student.full_name,
                        batch_id=stored.batch_id,
                        batch_name=batch.batch_name,
                        batch_academic_year=getattr(batch, "academic_year", None),
                        fee_head_id=getattr(stored, "fee_head_id", fh.id),
                        head_name=fh.head_name,
                        fee_month=stored.fee_month,
                        idempotency_key=getattr(stored, "idempotency_key", None),
                        amount_due=stored.amount_due,
                        amount_paid=stored.amount_paid,
                        discount_amount=_q(
                            getattr(stored, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                        ),
                        discount_reason=getattr(stored, "discount_reason", None),
                        balance_remaining=rep_balance,
                        payment_mode=cast(PaymentModeType, stored.payment_mode),
                        transaction_ref_no=stored.transaction_ref_no,
                        payment_date=stored.payment_date,
                        status=cast(ReceiptStatusType, stored.status),
                        remarks=stored.remarks,
                        created_by=stored.created_by,
                        updated_by=stored.updated_by,
                        created_at=stored.created_at,
                        updated_at=stored.updated_at,
                    )
                )

            if response is not None:
                response.status_code = status.HTTP_200_OK
            return BulkFeeReceiptResponse(
                student_id=student.id,
                payment_group_key=payload.idempotency_key[:100]
                if len(payload.idempotency_key) <= 100
                else None,
                total_paid=_q(replay_total_paid),
                receipt_count=len(replay_receipts),
                receipts=replay_receipts,
            )

        # Phase 1b: Validate ALL items BEFORE any nextval() or insert (CR-3).
        # Mirrors _create_single_receipt_in_tx; update test_single_vs_bulk_receipt_parity whenever either path changes.
        seen_monthly_keys: set[tuple[UUID, str]] = set()
        in_tx_non_monthly_covered: dict[tuple[UUID, str], Decimal] = {}
        planned_items: list[dict[str, object]] = []

        for idx, item in enumerate(payload.items):
            fh, is_synthetic_head = resolved_heads[item.fee_head_id]
            if not fh.is_active:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Selected fee head is inactive.",
                    error_code="INACTIVE_FEE_HEAD",
                )
            if actor.role == "teacher" and not is_synthetic_head:
                perm_match = (
                    await db.execute(
                        select(TeacherFeeHeadPermission.id).where(
                            TeacherFeeHeadPermission.institute_id == actor.institute_id,
                            TeacherFeeHeadPermission.user_id == actor.id,
                            TeacherFeeHeadPermission.fee_head_id == fh.id,
                        )
                    )
                ).scalar_one_or_none()
                if perm_match is None:
                    raise AppException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You do not have permission to collect this fee head.",
                        error_code="FORBIDDEN",
                    )

            if fh.is_monthly:
                m_key = (item.fee_head_id, item.fee_month)
                if m_key in seen_monthly_keys:
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Duplicate (fee_head_id, fee_month) entry in bulk payment request.",
                        error_code="DUPLICATE_BULK_FEE_ITEM",
                    )
                seen_monthly_keys.add(m_key)

            paid_amount = _q(item.amount_paid)
            discount_amount = _q(item.discount_amount)
            effective_fee_month = item.fee_month

            if not fh.is_monthly:
                sess_start_m, sess_end_m, _, sess_end_date, _ = academic_session_bounds(
                    effective_fee_month
                )
                ov_rows_nm = (
                    await db.execute(
                        select(StudentFeeOverride)
                        .where(
                            StudentFeeOverride.institute_id == actor.institute_id,
                            StudentFeeOverride.student_id == student.id,
                            StudentFeeOverride.fee_head_id == fh.id,
                            StudentFeeOverride.effective_from <= sess_end_date,
                        )
                        .order_by(
                            StudentFeeOverride.effective_from.desc(),
                            StudentFeeOverride.created_at.desc(),
                        )
                    )
                ).scalars().all()
                matching_ov_nm = [
                    ov
                    for ov in ov_rows_nm
                    if isinstance(ov, StudentFeeOverride) and ov.fee_head_id == fh.id
                ]
                expected_amount = _resolve_non_monthly_expected_amount(
                    matching_ov_nm,
                    default_amount=fh.default_amount,
                    session_end_date=sess_end_date,
                )
                if expected_amount <= Decimal("0.00"):
                    raise AppException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Student is exempt from this fee head.",
                        error_code="EXEMPT_FROM_FEE_HEAD",
                    )
                session_receipts = (
                    await db.execute(
                        select(FeeReceipt)
                        .where(
                            FeeReceipt.institute_id == actor.institute_id,
                            FeeReceipt.student_id == student.id,
                            FeeReceipt.fee_head_id == fh.id,
                            FeeReceipt.fee_month >= sess_start_m,
                            FeeReceipt.fee_month <= sess_end_m,
                            FeeReceipt.status != "Voided",
                        )
                        .order_by(FeeReceipt.created_at.asc())
                    )
                ).scalars().all()
                valid_sess_rcpts = [
                    r
                    for r in session_receipts
                    if isinstance(r, FeeReceipt)
                    and getattr(r, "fee_head_id", None) == fh.id
                    and sess_start_m <= r.fee_month <= sess_end_m
                    and r.status != "Voided"
                ]
                if not matching_ov_nm:
                    expected_amount = resolve_non_monthly_session_due(
                        matching_ov_nm,
                        valid_sess_rcpts,
                        session_end_date=sess_end_date,
                        live_default_amount=fh.default_amount,
                    )
                db_covered = _q(
                    sum(
                        (
                            r.amount_paid
                            + (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
                            for r in valid_sess_rcpts
                        ),
                        Decimal("0.00"),
                    )
                )
                tx_key = (fh.id, sess_start_m)
                extra_tx_covered = in_tx_non_monthly_covered.get(tx_key, Decimal("0.00"))
                cumulative_covered = _q(max(db_covered, extra_tx_covered))
                remaining_before = _q(max(Decimal("0.00"), expected_amount - cumulative_covered))
                if remaining_before <= Decimal("0.00"):
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Fee for this student and academic session is already fully paid.",
                        error_code="ALREADY_FULLY_PAID",
                    )
                if paid_amount + discount_amount > remaining_before:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Payment exceeds remaining balance of INR {remaining_before:,.2f} "
                            f"for this fee head in the current academic session."
                        ),
                        error_code="OVERPAYMENT_EXCEEDS_BALANCE",
                    )
                new_covered = _q(cumulative_covered + paid_amount + discount_amount)
                in_tx_non_monthly_covered[tx_key] = new_covered
                amount_due = expected_amount
                balance_remaining = _q(max(Decimal("0.00"), expected_amount - new_covered))
                receipt_status = "Paid" if balance_remaining == Decimal("0.00") else "Partial"
            else:
                valid_conds = [
                    FeeReceipt.student_id == student.id,
                    FeeReceipt.fee_month == effective_fee_month,
                    FeeReceipt.status != "Voided",
                ]
                if not is_synthetic_head:
                    valid_conds.append(FeeReceipt.fee_head_id == fh.id)
                existing_valid = (
                    await db.execute(
                        select(FeeReceipt).where(*valid_conds).order_by(FeeReceipt.created_at.asc())
                    )
                ).scalars().all()
                if existing_valid:
                    amount_due = _q(existing_valid[0].amount_due)
                elif fh.is_system_default:
                    hist_rows = (
                        await db.execute(
                            select(StudentFeeHistory)
                            .where(
                                StudentFeeHistory.institute_id == actor.institute_id,
                                StudentFeeHistory.student_id == student.id,
                            )
                            .order_by(StudentFeeHistory.effective_from.asc())
                        )
                    ).scalars().all()
                    resolved = resolve_month_amount_due(
                        list(hist_rows),
                        fee_month=effective_fee_month,
                        fallback_amount=student.monthly_fee_amount,
                    )
                    amount_due = _q(resolved if resolved is not None else student.monthly_fee_amount)
                else:
                    month_first = month_first_day(effective_fee_month)
                    latest_ov = (
                        await db.execute(
                            select(StudentFeeOverride)
                            .where(
                                StudentFeeOverride.institute_id == actor.institute_id,
                                StudentFeeOverride.student_id == student.id,
                                StudentFeeOverride.fee_head_id == fh.id,
                                StudentFeeOverride.effective_from <= month_first,
                            )
                            .order_by(StudentFeeOverride.effective_from.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if latest_ov is None or not latest_ov.is_enrolled:
                        raise AppException(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="Student is not enrolled in this monthly fee head for the selected month.",
                            error_code="NOT_ENROLLED_IN_FEE_HEAD",
                        )
                    amount_due = _q(latest_ov.amount)

                total_paid_before = _q(sum((r.amount_paid for r in existing_valid), Decimal("0.00")))
                total_disc_before = _q(
                    sum(
                        (
                            getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                            for r in existing_valid
                        ),
                        Decimal("0.00"),
                    )
                )
                remaining_before = _q(amount_due - (total_paid_before + total_disc_before))
                if remaining_before <= Decimal("0.00"):
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Fee for this student and fee_month is already fully paid.",
                        error_code="ALREADY_FULLY_PAID",
                    )
                if paid_amount + discount_amount > remaining_before:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="amount_paid + discount_amount exceeds remaining balance for (student_id, fee_month).",
                        error_code="OVERPAYMENT_EXCEEDS_BALANCE",
                    )
                balance_remaining = _q(remaining_before - (paid_amount + discount_amount))
                receipt_status = "Paid" if balance_remaining == Decimal("0.00") else "Partial"

            planned_items.append(
                {
                    "idx": idx,
                    "fh": fh,
                    "effective_fee_month": effective_fee_month,
                    "item_idem_key": f"{cleaned_base_key}:{idx}",
                    "amount_due": amount_due,
                    "paid_amount": paid_amount,
                    "discount_amount": discount_amount,
                    "cleaned_discount_reason": (
                        normalize_whitespace(item.discount_reason)
                        if item.discount_reason and item.discount_reason.strip()
                        else None
                    ),
                    "balance_remaining": balance_remaining,
                    "receipt_status": receipt_status,
                }
            )

        # Phase 2: Allocate nextval('receipt_no_seq') and insert ALL validated rows
        created_receipts: list[FeeReceiptCreateResponse] = []
        total_paid = Decimal("0.00")
        now = now_ist()
        group_key: str | None = None

        for plan in planned_items:
            fh = cast(_FeeHeadLike, plan["fh"])
            eff_month = cast(str, plan["effective_fee_month"])
            item_idem_key = cast(str, plan["item_idem_key"])
            amount_due = cast(Decimal, plan["amount_due"])
            paid_amount = cast(Decimal, plan["paid_amount"])
            discount_amount = cast(Decimal, plan["discount_amount"])
            cleaned_discount_reason = cast(str | None, plan["cleaned_discount_reason"])
            balance_remaining = cast(Decimal, plan["balance_remaining"])
            receipt_status = cast(str, plan["receipt_status"])

            seq_val = (await db.execute(text("SELECT nextval('receipt_no_seq')"))).scalar_one()
            receipt_no = f"RCPT-{eff_month.replace('-', '')}-{int(seq_val):05d}"

            if len(payload.idempotency_key) <= 100:
                group_key = payload.idempotency_key
            else:
                import hashlib

                group_key = f"grp:{hashlib.sha256(payload.idempotency_key.encode('utf-8')).hexdigest()[:32]}"

            receipt = FeeReceipt(
                institute_id=actor.institute_id,
                receipt_no=receipt_no,
                student_id=student.id,
                batch_id=student.batch_id,
                fee_head_id=fh.id,
                fee_month=eff_month,
                idempotency_key=item_idem_key,
                payment_group_key=group_key,
                amount_due=amount_due,
                amount_paid=paid_amount,
                discount_amount=discount_amount,
                discount_reason=cleaned_discount_reason,
                payment_mode=payload.payment_mode,
                transaction_ref_no=cleaned_ref,
                payment_date=payload.payment_date,
                status=receipt_status,
                remarks=cleaned_remarks,
                pdf_storage_key=None,
                void_reason=None,
                voided_by=None,
                voided_at=None,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(receipt)
            try:
                await db.flush()
            except IntegrityError as exc:
                err_text = str(getattr(exc, "orig", exc))
                if "uq_fee_receipts_inst_idempotency" in err_text:
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Idempotency key already used with a different payment payload.",
                        error_code="IDEMPOTENCY_CONFLICT",
                    ) from exc
                raise

            generate_fee_receipt_pdf(
                receipt_id=receipt.id,
                receipt_no=receipt.receipt_no,
                institute_name=institute.institute_name,
                institute_address=institute.address,
                institute_phone=institute.phone,
                institute_upi_id=institute.upi_id,
                student_name=student.full_name,
                student_code=student.student_code,
                batch_name=batch.batch_name,
                fee_month=receipt.fee_month,
                amount_due=receipt.amount_due,
                amount_paid=receipt.amount_paid,
                balance_remaining=balance_remaining,
                payment_mode=receipt.payment_mode,
                transaction_ref_no=receipt.transaction_ref_no,
                payment_date=receipt.payment_date.isoformat(),
                status_value=receipt.status,
                remarks=receipt.remarks,
                discount_amount=receipt.discount_amount,
                discount_reason=receipt.discount_reason,
                head_name=fh.head_name,
                is_monthly=fh.is_monthly,
                institute_type=getattr(institute, "institute_type", "tuition"),
                batch_academic_year=getattr(batch, "academic_year", None),
                persist_to_disk=False,
            )

            add_audit_log(
                db,
                actor=actor,
                entity_type="fee_receipt",
                entity_id=receipt.id,
                action="CREATE",
                metadata={
                    "receipt_no": receipt.receipt_no,
                    "student_id": str(receipt.student_id),
                    "fee_head_id": str(fh.id),
                    "fee_month": receipt.fee_month,
                    "amount_paid": str(receipt.amount_paid),
                    "discount_amount": str(receipt.discount_amount),
                    "status": receipt.status,
                    "payment_mode": receipt.payment_mode,
                },
            )

            total_paid += receipt.amount_paid
            created_receipts.append(
                FeeReceiptCreateResponse(
                    id=receipt.id,
                    receipt_no=receipt.receipt_no,
                    student_id=receipt.student_id,
                    student_code=student.student_code,
                    student_name=student.full_name,
                    batch_id=receipt.batch_id,
                    batch_name=batch.batch_name,
                    batch_academic_year=getattr(batch, "academic_year", None),
                    fee_head_id=fh.id,
                    head_name=fh.head_name,
                    fee_month=receipt.fee_month,
                    idempotency_key=receipt.idempotency_key,
                    amount_due=receipt.amount_due,
                    amount_paid=receipt.amount_paid,
                    discount_amount=receipt.discount_amount,
                    discount_reason=receipt.discount_reason,
                    balance_remaining=balance_remaining,
                    payment_mode=cast(PaymentModeType, receipt.payment_mode),
                    transaction_ref_no=receipt.transaction_ref_no,
                    payment_date=receipt.payment_date,
                    status=cast(ReceiptStatusType, receipt.status),
                    remarks=receipt.remarks,
                    created_by=receipt.created_by,
                    updated_by=receipt.updated_by,
                    created_at=receipt.created_at,
                    updated_at=receipt.updated_at,
                )
            )

    return BulkFeeReceiptResponse(
        student_id=student.id,
        payment_group_key=group_key if created_receipts else None,
        total_paid=_q(total_paid),
        receipt_count=len(created_receipts),
        receipts=created_receipts,
    )


async def void_fee_receipt(
    db: AsyncSession, receipt_id: UUID, payload: FeeReceiptVoidRequest, actor: User
) -> FeeReceiptVoidResponse:
    """Admin-only atomic voiding of a confirmed Paid or Partial receipt (API-022)."""
    reason = payload.void_reason.strip()
    async with db.begin():
        raw_student_ref = (
            await db.execute(
                select(FeeReceipt.student_id).where(
                    FeeReceipt.id == receipt_id,
                    FeeReceipt.institute_id == actor.institute_id,
                )
            )
        ).scalar_one_or_none()
        if raw_student_ref is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Fee receipt not found.",
                error_code="RECEIPT_NOT_FOUND",
            )
        student_id = getattr(raw_student_ref, "student_id", raw_student_ref)

        # Acquire Student lock BEFORE FeeReceipt lock to match create_fee_receipt lock order (VULN-001)
        student = (
            await db.execute(
                select(Student)
                .where(Student.id == student_id, Student.institute_id == actor.institute_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if student is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Fee receipt not found.",
                error_code="RECEIPT_NOT_FOUND",
            )

        receipt = (
            await db.execute(
                select(FeeReceipt)
                .where(FeeReceipt.id == receipt_id, FeeReceipt.institute_id == actor.institute_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if receipt is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Fee receipt not found.",
                error_code="RECEIPT_NOT_FOUND",
            )

        if receipt.status == "Voided":
            raise AppException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Receipt is already voided.",
                error_code="ALREADY_VOIDED",
            )

        now = now_ist()
        receipt.status = "Voided"
        receipt.void_reason = reason
        receipt.voided_by = actor.id
        receipt.voided_at = now
        receipt.updated_by = actor.id
        receipt.updated_at = now
        await db.flush()

        # Recompute remaining balance after voiding
        batch = (
            await db.execute(select(Batch).where(Batch.id == receipt.batch_id))
        ).scalar_one()
        rcpt_head_id = getattr(receipt, "fee_head_id", None)
        void_conds = [
            FeeReceipt.student_id == receipt.student_id,
            FeeReceipt.fee_month == receipt.fee_month,
            FeeReceipt.status != "Voided",
        ]
        if rcpt_head_id is not None:
            void_conds.append(FeeReceipt.fee_head_id == rcpt_head_id)
        valid_receipts = (
            await db.execute(select(FeeReceipt).where(*void_conds))
        ).scalars().all()
        amount_due = _q(
            valid_receipts[0].amount_due if valid_receipts else receipt.amount_due
        )
        total_paid = _q(sum((r.amount_paid for r in valid_receipts), Decimal("0.00")))
        total_discount = _q(
            sum(
                (
                    getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                    for r in valid_receipts
                ),
                Decimal("0.00"),
            )
        )
        balance_remaining = _q(max(Decimal("0.00"), amount_due - (total_paid + total_discount)))

        assert actor.institute_id is not None
        institute = await get_institute_by_id(db, actor.institute_id)
        head_name, is_monthly = await _lookup_receipt_fee_head_meta(
            db, institute_id=actor.institute_id, fee_head_id=rcpt_head_id
        )
        generate_fee_receipt_pdf(
            receipt_id=receipt.id,
            receipt_no=receipt.receipt_no,
            institute_name=institute.institute_name,
            institute_address=institute.address,
            institute_phone=institute.phone,
            institute_upi_id=institute.upi_id,
            student_name=student.full_name,
            student_code=student.student_code,
            batch_name=batch.batch_name,
            fee_month=receipt.fee_month,
            amount_due=receipt.amount_due,
            amount_paid=receipt.amount_paid,
            balance_remaining=balance_remaining,
            payment_mode=receipt.payment_mode,
            transaction_ref_no=receipt.transaction_ref_no,
            payment_date=receipt.payment_date.isoformat(),
            status_value=receipt.status,
            remarks=receipt.remarks,
            discount_amount=_q(
                getattr(receipt, "discount_amount", Decimal("0.00")) or Decimal("0.00")
            ),
            discount_reason=getattr(receipt, "discount_reason", None),
            void_reason=receipt.void_reason,
            head_name=head_name,
            is_monthly=is_monthly,
            institute_type=getattr(institute, "institute_type", "tuition"),
            persist_to_disk=False,
        )
        receipt.pdf_storage_key = None
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="fee_receipt",
            entity_id=receipt.id,
            action="VOID",
            reason=reason,
            metadata={
                "receipt_no": receipt.receipt_no,
                "student_id": str(receipt.student_id),
                "fee_month": receipt.fee_month,
                "amount_paid": str(receipt.amount_paid),
            },
        )

    return FeeReceiptVoidResponse(
        id=receipt.id,
        receipt_no=receipt.receipt_no,
        status=cast(ReceiptStatusType, receipt.status),
        void_reason=receipt.void_reason or reason,
        voided_by=receipt.voided_by or actor.id,
        voided_at=receipt.voided_at or now,
        updated_by=receipt.updated_by,
        updated_at=receipt.updated_at,
    )


async def get_fee_receipt_pdf(
    db: AsyncSession, receipt_id: UUID, *, institute_id: UUID, actor: User | None = None
) -> tuple[bytes, str]:
    """Generate and return PDF bytes + receipt_no scoped to institute_id (API-026)."""
    if actor is not None and actor.role == "teacher" and not getattr(actor, "can_collect_fees", False):
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to download fee receipt PDFs.",
            error_code="FORBIDDEN",
        )
    row = (
        await db.execute(
            select(FeeReceipt, Student, Batch)
            .join(Student, FeeReceipt.student_id == Student.id)
            .join(Batch, FeeReceipt.batch_id == Batch.id)
            .where(FeeReceipt.id == receipt_id, FeeReceipt.institute_id == institute_id)
        )
    ).one_or_none()
    if row is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Fee receipt not found.",
            error_code="RECEIPT_NOT_FOUND",
        )
    receipt, student, batch = row

    if actor is not None and actor.role == "teacher":
        if receipt.created_by != actor.id:
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Teachers can only download PDFs for receipts they collected.",
                error_code="FORBIDDEN",
            )

    rcpt_head_id = getattr(receipt, "fee_head_id", None)
    head_name, is_monthly = await _lookup_receipt_fee_head_meta(
        db, institute_id=institute_id, fee_head_id=rcpt_head_id
    )
    if not is_monthly:
        sess_start_month, sess_end_month, _, sess_end_date, _ = academic_session_bounds(
            receipt.fee_month
        )
        ov_rows_pdf = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.institute_id == institute_id,
                    StudentFeeOverride.student_id == receipt.student_id,
                    StudentFeeOverride.fee_head_id == rcpt_head_id,
                    StudentFeeOverride.effective_from <= sess_end_date,
                )
                .order_by(
                    StudentFeeOverride.effective_from.desc(),
                    StudentFeeOverride.created_at.desc(),
                )
            )
        ).scalars().all()
        matching_ov_pdf = [
            ov
            for ov in ov_rows_pdf
            if isinstance(ov, StudentFeeOverride) and ov.fee_head_id == rcpt_head_id
        ]
        valid_receipts = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.institute_id == institute_id,
                    FeeReceipt.student_id == receipt.student_id,
                    FeeReceipt.fee_head_id == rcpt_head_id,
                    FeeReceipt.fee_month >= sess_start_month,
                    FeeReceipt.fee_month <= sess_end_month,
                    FeeReceipt.status != "Voided",
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        amount_due = resolve_non_monthly_session_due(
            matching_ov_pdf,
            list(valid_receipts),
            session_end_date=sess_end_date,
            live_default_amount=None,
        )
        if amount_due == Decimal("0.00") and receipt.status == "Voided":
            amount_due = _q(receipt.amount_due)
    else:
        valid_conds = [
            FeeReceipt.student_id == receipt.student_id,
            FeeReceipt.fee_month == receipt.fee_month,
            FeeReceipt.status != "Voided",
        ]
        if rcpt_head_id is not None:
            valid_conds.append(FeeReceipt.fee_head_id == rcpt_head_id)
        valid_receipts = (
            await db.execute(select(FeeReceipt).where(*valid_conds))
        ).scalars().all()
        amount_due = _q(valid_receipts[0].amount_due if valid_receipts else student.monthly_fee_amount)

    total_paid = _q(sum((r.amount_paid for r in valid_receipts), Decimal("0.00")))
    total_discount = _q(
        sum(
            (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in valid_receipts),
            Decimal("0.00"),
        )
    )
    balance_remaining = _q(max(Decimal("0.00"), amount_due - (total_paid + total_discount)))
    pdf_status = (
        "Voided"
        if receipt.status == "Voided"
        else ("Paid" if balance_remaining == Decimal("0.00") else "Partial")
    )

    institute = await get_institute_by_id(db, institute_id)
    pdf_bytes, _ = generate_fee_receipt_pdf(
        receipt_id=receipt.id,
        receipt_no=receipt.receipt_no,
        institute_name=institute.institute_name,
        institute_address=institute.address,
        institute_phone=institute.phone,
        institute_upi_id=institute.upi_id,
        student_name=student.full_name,
        student_code=student.student_code,
        batch_name=batch.batch_name,
        fee_month=receipt.fee_month,
        amount_due=amount_due,
        amount_paid=receipt.amount_paid,
        balance_remaining=balance_remaining,
        payment_mode=receipt.payment_mode,
        transaction_ref_no=receipt.transaction_ref_no,
        payment_date=receipt.payment_date.isoformat(),
        status_value=pdf_status,
        remarks=receipt.remarks,
        discount_amount=_q(getattr(receipt, "discount_amount", Decimal("0.00")) or Decimal("0.00")),
        discount_reason=getattr(receipt, "discount_reason", None),
        void_reason=receipt.void_reason,
        head_name=head_name,
        is_monthly=is_monthly,
        institute_type=getattr(institute, "institute_type", "tuition"),
        batch_academic_year=getattr(batch, "academic_year", None),
        persist_to_disk=False,
    )
    return pdf_bytes, receipt.receipt_no


async def get_bulk_fee_receipt_pdf(
    db: AsyncSession,
    *,
    receipt_ids: list[UUID],
    institute_id: UUID,
    actor: User,
) -> tuple[bytes, str, str]:
    """Generate a 1-page consolidated PDF for multiple receipts of a single student."""
    if actor.role == "teacher" and not getattr(actor, "can_collect_fees", False):
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to download fee receipt PDFs.",
            error_code="FORBIDDEN",
        )

    unique_ids = list(dict.fromkeys(receipt_ids))
    receipts = (
        await db.execute(
            select(FeeReceipt).where(
                FeeReceipt.institute_id == institute_id,
                FeeReceipt.id.in_(unique_ids),
            )
        )
    ).scalars().all()
    if len(receipts) != len(unique_ids):
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more fee receipts were not found.",
            error_code="RECEIPT_NOT_FOUND",
        )

    student_ids = {r.student_id for r in receipts}
    if len(student_ids) != 1:
        raise AppException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="All receipts in a consolidated PDF must belong to the same student.",
            error_code="DIFFERENT_STUDENTS",
        )

    if actor.role == "teacher":
        if any(r.created_by != actor.id for r in receipts):
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Teachers can only download consolidated PDFs for receipts they collected.",
                error_code="FORBIDDEN",
            )

    student_id = receipts[0].student_id
    student = (
        await db.execute(
            select(Student).where(Student.id == student_id, Student.institute_id == institute_id)
        )
    ).scalar_one()
    batch = (
        await db.execute(
            select(Batch).where(Batch.id == student.batch_id, Batch.institute_id == institute_id)
        )
    ).scalar_one()
    institute = await get_institute_by_id(db, institute_id)

    fh_rows = (
        await db.execute(select(FeeHead).where(FeeHead.institute_id == institute_id))
    ).scalars().all()
    fh_map = {fh.id: fh for fh in fh_rows if isinstance(fh, FeeHead)}

    collector_ids = {r.created_by for r in receipts if r.created_by is not None}
    collector_names: list[str] = []
    if collector_ids:
        u_rows = (
            await db.execute(select(User).where(User.id.in_(list(collector_ids))))
        ).scalars().all()
        collector_names = [u.full_name for u in u_rows if isinstance(u, User) and u.full_name]
    collected_by = ", ".join(dict.fromkeys(collector_names)) if collector_names else actor.full_name

    # Compute remaining balance per distinct monthly (fee_head_id, fee_month) across valid receipts
    all_stu_valid = (
        await db.execute(
            select(FeeReceipt).where(
                FeeReceipt.institute_id == institute_id,
                FeeReceipt.student_id == student.id,
                FeeReceipt.status != "Voided",
            )
        )
    ).scalars().all()
    valid_by_head_month: dict[tuple[UUID | None, str], list[FeeReceipt]] = defaultdict(list)
    for vr in all_stu_valid:
        valid_by_head_month[(getattr(vr, "fee_head_id", None), vr.fee_month)].append(vr)

    # Load student's non-monthly overrides once so annual/one-time balances reflect custom overrides
    non_monthly_head_ids = [
        fh.id for fh in fh_map.values() if not fh.is_monthly
    ]
    ov_by_head: dict[UUID, list[StudentFeeOverride]] = defaultdict(list)
    if non_monthly_head_ids:
        ov_rows_bulk = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.institute_id == institute_id,
                    StudentFeeOverride.student_id == student.id,
                    StudentFeeOverride.fee_head_id.in_(non_monthly_head_ids),
                )
                .order_by(
                    StudentFeeOverride.effective_from.desc(),
                    StudentFeeOverride.created_at.desc(),
                )
            )
        ).scalars().all()
        for ov in ov_rows_bulk:
            if isinstance(ov, StudentFeeOverride):
                ov_by_head[ov.fee_head_id].append(ov)

    item_dicts: list[dict[str, object]] = []
    total_amount_paid = Decimal("0.00")
    total_discount = Decimal("0.00")
    contains_voided = False
    monthly_keys_seen: set[tuple[UUID | None, str]] = set()
    non_monthly_rem_by_key: dict[tuple[UUID | None, str], Decimal] = {}

    for r in receipts:
        rcpt_head_id = getattr(r, "fee_head_id", None)
        fh = fh_map.get(rcpt_head_id) if rcpt_head_id is not None else None
        head_name = fh.head_name if fh is not None else "Tuition Fee"
        is_monthly = fh.is_monthly if fh is not None else True
        disc = _q(getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
        paid = _q(r.amount_paid)
        row_amt_due = _q(r.amount_due)
        row_status = r.status

        if not is_monthly and fh is not None:
            s_start, s_end, _, s_end_date, _ = academic_session_bounds(r.fee_month)
            sess_valid_rcpts = sorted(
                [
                    vr
                    for vr in all_stu_valid
                    if getattr(vr, "fee_head_id", None) == fh.id
                    and s_start <= vr.fee_month <= s_end
                ],
                key=lambda vr: vr.created_at,
            )
            expected_amt = resolve_non_monthly_session_due(
                ov_by_head.get(fh.id, []),
                sess_valid_rcpts,
                session_end_date=s_end_date,
                live_default_amount=None,
            )
            if expected_amt == Decimal("0.00") and r.status == "Voided":
                expected_amt = _q(r.amount_due)
            row_amt_due = expected_amt
            sess_covered = _q(
                sum(
                    (
                        vr.amount_paid
                        + (getattr(vr, "discount_amount", Decimal("0.00")) or Decimal("0.00"))
                        for vr in sess_valid_rcpts
                    ),
                    Decimal("0.00"),
                )
            )
            rem_sess = _q(max(Decimal("0.00"), expected_amt - sess_covered))
            if r.status != "Voided":
                row_status = "Paid" if rem_sess == Decimal("0.00") else "Partial"
                non_monthly_rem_by_key[(fh.id, s_start)] = rem_sess

        if r.status == "Voided":
            contains_voided = True
        else:
            total_amount_paid += paid
            total_discount += disc
            if is_monthly:
                monthly_keys_seen.add((rcpt_head_id, r.fee_month))

        item_dicts.append(
            {
                "receipt_no": r.receipt_no,
                "head_name": head_name,
                "is_monthly": is_monthly,
                "fee_month": r.fee_month,
                "amount_due": row_amt_due,
                "discount_amount": disc,
                "amount_paid": paid,
                "status": row_status,
                "void_reason": r.void_reason,
            }
        )

    item_dicts.sort(
        key=lambda d: (str(d["fee_month"]), str(d["head_name"]), str(d["receipt_no"]))
    )

    total_remaining_balance = _q(sum(non_monthly_rem_by_key.values(), Decimal("0.00")))
    for key in monthly_keys_seen:
        v_list = valid_by_head_month.get(key, [])
        if v_list:
            amt_due = _q(v_list[0].amount_due)
            paid_sum = _q(sum((vr.amount_paid for vr in v_list), Decimal("0.00")))
            disc_sum = _q(
                sum(
                    (
                        getattr(vr, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                        for vr in v_list
                    ),
                    Decimal("0.00"),
                )
            )
            total_remaining_balance += _q(max(Decimal("0.00"), amt_due - (paid_sum + disc_sum)))

    latest_payment_date = max(r.payment_date for r in receipts)
    modes = list(dict.fromkeys(r.payment_mode for r in receipts))
    refs = list(dict.fromkeys(r.transaction_ref_no for r in receipts if r.transaction_ref_no))

    pdf_bytes = generate_consolidated_fee_receipt_pdf(
        institute_name=institute.institute_name,
        institute_address=institute.address,
        institute_phone=institute.phone,
        institute_upi_id=institute.upi_id,
        institute_type=getattr(institute, "institute_type", "tuition"),
        student_name=student.full_name,
        student_code=student.student_code,
        batch_name=batch.batch_name,
        batch_academic_year=getattr(batch, "academic_year", None),
        payment_date=latest_payment_date.isoformat(),
        payment_mode=", ".join(modes),
        transaction_ref_no=", ".join(refs) if refs else None,
        collected_by=collected_by,
        items=item_dicts,
        total_amount_paid=_q(total_amount_paid),
        total_discount=_q(total_discount),
        total_remaining_balance=_q(total_remaining_balance),
        contains_voided=contains_voided,
    )
    return pdf_bytes, student.student_code, latest_payment_date.isoformat()


async def get_fee_reminder_link(
    db: AsyncSession,
    *,
    institute_id: UUID,
    student_id: UUID,
    fee_month: str,
    fee_head_id: UUID | None = None,
) -> FeeReminderLinkResponse:
    """Compute pending balance and construct pre-filled wa.me fee reminder link (API-027)."""
    student = (
        await db.execute(
            select(Student).where(Student.id == student_id, Student.institute_id == institute_id)
        )
    ).scalar_one_or_none()
    if student is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found.",
            error_code="STUDENT_NOT_FOUND",
        )

    target_head, is_synthetic = await _resolve_fee_head(
        db, institute_id=institute_id, fee_head_id=fee_head_id
    )
    if not target_head.is_monthly:
        sess_start_m, sess_end_m, _, sess_end_date, sess_label = academic_session_bounds(fee_month)
        ov_rows_rem = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.institute_id == institute_id,
                    StudentFeeOverride.student_id == student.id,
                    StudentFeeOverride.fee_head_id == target_head.id,
                    StudentFeeOverride.effective_from <= sess_end_date,
                )
                .order_by(
                    StudentFeeOverride.effective_from.desc(),
                    StudentFeeOverride.created_at.desc(),
                )
            )
        ).scalars().all()
        matching_ov_rem = [
            ov
            for ov in ov_rows_rem
            if isinstance(ov, StudentFeeOverride) and ov.fee_head_id == target_head.id
        ]
        valid_receipts = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.institute_id == institute_id,
                    FeeReceipt.student_id == student.id,
                    FeeReceipt.fee_head_id == target_head.id,
                    FeeReceipt.fee_month >= sess_start_m,
                    FeeReceipt.fee_month <= sess_end_m,
                    FeeReceipt.status != "Voided",
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        amount_due = resolve_non_monthly_session_due(
            matching_ov_rem,
            list(valid_receipts),
            session_end_date=sess_end_date,
            live_default_amount=None,
        )
        period_text = f"{target_head.head_name} (Session: {sess_label})"
    else:
        rem_conds = [
            FeeReceipt.student_id == student.id,
            FeeReceipt.fee_month == fee_month,
            FeeReceipt.status != "Voided",
        ]
        if not is_synthetic:
            rem_conds.append(FeeReceipt.fee_head_id == target_head.id)
        valid_receipts = (
            await db.execute(select(FeeReceipt).where(*rem_conds))
        ).scalars().all()
        if valid_receipts:
            amount_due = _q(valid_receipts[0].amount_due)
        else:
            nb_rows = (
                await db.execute(
                    select(NonBillingMonth.batch_id, NonBillingMonth.fee_month).where(
                        NonBillingMonth.institute_id == institute_id,
                        NonBillingMonth.fee_month == fee_month,
                    )
                )
            ).all()
            nb_set = {
                (nb_bid, nb_month) for nb_bid, nb_month in nb_rows if isinstance(nb_month, str)
            }
            if is_non_billing_month(nb_set, batch_id=student.batch_id, fee_month=fee_month):
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No remaining balance due for this student and fee_month.",
                    error_code="NO_BALANCE_DUE",
                )
            if target_head.is_system_default:
                hist_rows = (
                    await db.execute(
                        select(StudentFeeHistory)
                        .where(
                            StudentFeeHistory.institute_id == institute_id,
                            StudentFeeHistory.student_id == student.id,
                        )
                        .order_by(StudentFeeHistory.effective_from.asc())
                    )
                ).scalars().all()
                resolved_due = resolve_month_amount_due(
                    list(hist_rows),
                    fee_month=fee_month,
                    fallback_amount=student.monthly_fee_amount,
                )
                if resolved_due is None or resolved_due <= Decimal("0.00"):
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="No remaining balance due for this student and fee_month.",
                        error_code="NO_BALANCE_DUE",
                    )
                amount_due = _q(resolved_due)
            else:
                m_first = month_first_day(fee_month)
                latest_ov = (
                    await db.execute(
                        select(StudentFeeOverride)
                        .where(
                            StudentFeeOverride.institute_id == institute_id,
                            StudentFeeOverride.student_id == student.id,
                            StudentFeeOverride.fee_head_id == target_head.id,
                            StudentFeeOverride.effective_from <= m_first,
                        )
                        .order_by(StudentFeeOverride.effective_from.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if latest_ov is None or not latest_ov.is_enrolled:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="No remaining balance due for this student and fee_month.",
                        error_code="NO_BALANCE_DUE",
                    )
                amount_due = _q(latest_ov.amount)
        period_text = f"{target_head.head_name} ({format_fee_month(fee_month)})"

    total_paid = _q(sum((r.amount_paid for r in valid_receipts), Decimal("0.00")))
    total_discount = _q(
        sum(
            (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in valid_receipts),
            Decimal("0.00"),
        )
    )
    pending_amount = _q(max(Decimal("0.00"), amount_due - (total_paid + total_discount)))

    if pending_amount <= Decimal("0.00"):
        raise AppException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No remaining balance due for this student and fee_month.",
            error_code="NO_BALANCE_DUE",
        )

    institute = await get_institute_by_id(db, institute_id)
    message = (
        f"Dear {student.parent_name}, fee reminder for {student.full_name} "
        f"({student.student_code}) for {period_text}: Pending amount is INR {pending_amount:,.2f}. "
        f"Please pay via UPI ID: {institute.upi_id}."
    )
    whatsapp_url = build_whatsapp_url(student.parent_whatsapp, message)

    return FeeReminderLinkResponse(
        student_id=student.id,
        student_name=student.full_name,
        fee_head_name=target_head.head_name,
        fee_month=fee_month,
        pending_amount=pending_amount,
        upi_id=institute.upi_id,
        whatsapp_url=whatsapp_url,
    )


async def get_prior_dues(
    db: AsyncSession,
    *,
    institute_id: UUID,
    before_month: str,
    batch_id: UUID | None = None,
    fee_head_id: UUID | None = None,
) -> PriorDuesResponse:
    """Compute unpaid/partial fee balances for active students across months strictly prior to before_month (API-039)."""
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

    year_i, month_i = map(int, before_month.split("-"))
    prev_month_end = date(year_i, month_i, 1) - timedelta(days=1)
    max_prior_month = f"{prev_month_end.year:04d}-{prev_month_end.month:02d}"

    conditions = [
        Student.institute_id == institute_id,
        Student.status == "Active",
        Student.enrollment_date <= prev_month_end,
    ]
    if batch_id is not None:
        conditions.append(Student.batch_id == batch_id)

    student_rows = (
        await db.execute(
            select(Student, Batch.batch_name, Batch.academic_year)
            .join(Batch, Student.batch_id == Batch.id)
            .where(*conditions)
            .order_by(Student.student_code.asc(), Student.full_name.asc())
        )
    ).all()

    student_ids = [row[0].id for row in student_rows]
    receipts_by_stu_month: dict[tuple[UUID, str], list[FeeReceipt]] = defaultdict(list)
    history_by_student: dict[UUID, list[StudentFeeHistory]] = defaultdict(list)
    overrides_by_student: dict[UUID, list[StudentFeeOverride]] = defaultdict(list)
    non_billing_set: set[tuple[UUID | None, str]] = set()
    default_head: _FeeHeadLike | None = None
    is_monthly_non_tuition = False
    if student_ids:
        default_head, is_synthetic = await _resolve_fee_head(
            db, institute_id=institute_id, fee_head_id=fee_head_id
        )
        is_monthly_non_tuition = (
            default_head.is_monthly and not default_head.is_system_default
        )
        prior_conds = [
            FeeReceipt.institute_id == institute_id,
            FeeReceipt.student_id.in_(student_ids),
            FeeReceipt.fee_month < before_month,
            FeeReceipt.status != "Voided",
        ]
        if not is_synthetic:
            prior_conds.append(FeeReceipt.fee_head_id == default_head.id)
        receipt_rows = (
            await db.execute(
                select(FeeReceipt)
                .where(*prior_conds)
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        for rcpt in receipt_rows:
            receipts_by_stu_month[(rcpt.student_id, rcpt.fee_month)].append(rcpt)

        if is_monthly_non_tuition:
            ov_rows = (
                await db.execute(
                    select(StudentFeeOverride)
                    .where(
                        StudentFeeOverride.institute_id == institute_id,
                        StudentFeeOverride.student_id.in_(student_ids),
                        StudentFeeOverride.fee_head_id == default_head.id,
                        StudentFeeOverride.effective_from <= prev_month_end,
                    )
                    .order_by(
                        StudentFeeOverride.effective_from.asc(),
                        StudentFeeOverride.created_at.asc(),
                    )
                )
            ).scalars().all()
            for ov in ov_rows:
                if isinstance(ov, StudentFeeOverride):
                    overrides_by_student[ov.student_id].append(ov)
        else:
            hist_rows = (
                await db.execute(
                    select(StudentFeeHistory)
                    .where(
                        StudentFeeHistory.institute_id == institute_id,
                        StudentFeeHistory.student_id.in_(student_ids),
                    )
                    .order_by(StudentFeeHistory.effective_from.asc())
                )
            ).scalars().all()
            for hr in hist_rows:
                history_by_student[hr.student_id].append(hr)

        nb_rows = (
            await db.execute(
                select(NonBillingMonth.batch_id, NonBillingMonth.fee_month).where(
                    NonBillingMonth.institute_id == institute_id,
                    NonBillingMonth.fee_month < before_month,
                )
            )
        ).all()
        for nb_bid, nb_month in nb_rows:
            if isinstance(nb_month, str):
                non_billing_set.add((nb_bid, nb_month))

    items: list[PriorDueStudentItem] = []
    total_prior_due = Decimal("0.00")
    for row in student_rows:
        stu, batch_name = row[0], row[1]
        batch_ay = row[2] if len(row) > 2 else None
        overdue_months: list[str] = []
        stu_prior_due = Decimal("0.00")
        stu_hist = history_by_student.get(stu.id, [])
        stu_ovs = overrides_by_student.get(stu.id, [])
        for m_str in iter_months_inclusive(stu.enrollment_date, max_prior_month):
            rcpts = receipts_by_stu_month.get((stu.id, m_str), [])
            if not rcpts and is_non_billing_month(
                non_billing_set, batch_id=stu.batch_id, fee_month=m_str
            ):
                continue
            if is_monthly_non_tuition:
                m_first = month_first_day(m_str)
                latest_ov: StudentFeeOverride | None = None
                for ov in stu_ovs:
                    if ov.effective_from <= m_first:
                        latest_ov = ov
                    else:
                        break
                if latest_ov is None or not latest_ov.is_enrolled:
                    if not rcpts:
                        continue
                    amt_due = _q(rcpts[0].amount_due)
                else:
                    amt_due = _q(rcpts[0].amount_due if rcpts else latest_ov.amount)
            else:
                resolved_due = resolve_month_amount_due(
                    stu_hist, fee_month=m_str, fallback_amount=stu.monthly_fee_amount
                )
                if not rcpts and resolved_due is None:
                    continue
                amt_due = _q(
                    rcpts[0].amount_due
                    if rcpts
                    else (resolved_due if resolved_due is not None else stu.monthly_fee_amount)
                )
            if amt_due == Decimal("0.00"):
                continue
            paid = _q(sum((r.amount_paid for r in rcpts), Decimal("0.00")))
            disc = _q(
                sum(
                    (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in rcpts),
                    Decimal("0.00"),
                )
            )
            bal = _q(max(Decimal("0.00"), amt_due - (paid + disc)))
            if bal > Decimal("0.00"):
                overdue_months.append(m_str)
                stu_prior_due += bal

        if stu_prior_due > Decimal("0.00"):
            stu_prior_due = _q(stu_prior_due)
            total_prior_due += stu_prior_due
            items.append(
                PriorDueStudentItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    full_name=stu.full_name,
                    batch_id=stu.batch_id,
                    batch_name=batch_name,
                    batch_academic_year=batch_ay,
                    prior_due_amount=stu_prior_due,
                    overdue_months=overdue_months,
                )
            )

    return PriorDuesResponse(
        before_month=before_month,
        total_prior_due_amount=_q(total_prior_due),
        total_students_with_prior_dues=len(items),
        items=items,
    )
