"""Fee ledger, receipt creation, void workflow, PDF generation, and WhatsApp reminder service."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import (
    build_whatsapp_url,
    escape_ilike,
    is_month_overdue,
    iter_months_inclusive,
    month_start_end,
    normalize_whitespace,
    now_ist,
    today_ist,
)

TWO_PLACES = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES)
from app.models.batch import Batch
from app.models.fee_receipt import FeeReceipt
from app.models.non_billing_month import NonBillingMonth
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.user import User
from app.schemas.fee import (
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
from app.services.fee_history_service import is_non_billing_month, resolve_month_amount_due
from app.services.pdf_service import generate_fee_receipt_pdf
from app.services.settings_service import get_institute_by_id


async def get_monthly_fee_ledger(
    db: AsyncSession,
    *,
    institute_id: UUID,
    fee_month: str,
    batch_id: UUID | None,
    status_filter: str | None,
    search: str | None,
    page: int,
    page_size: int,
) -> FeeLedgerResponse:
    """Compute monthly fee ledger per student scoped to institute_id (API-019)."""
    _, month_end = month_start_end(fee_month)
    today = today_ist()

    students_with_receipts_subq = (
        select(FeeReceipt.student_id)
        .where(FeeReceipt.institute_id == institute_id, FeeReceipt.fee_month == fee_month)
        .distinct()
    )

    conditions = [
        Student.institute_id == institute_id,
        or_(
            (Student.status == "Active") & (Student.enrollment_date <= month_end),
            Student.id.in_(students_with_receipts_subq),
        ),
    ]
    if batch_id is not None:
        conditions.append(Student.batch_id == batch_id)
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
            select(Student, Batch.batch_name)
            .join(Batch, Student.batch_id == Batch.id)
            .where(*conditions)
            .order_by(Student.student_code.asc(), Student.full_name.asc())
        )
    ).all()

    student_ids = [stu.id for stu, _ in student_rows]
    receipts_by_student: dict[UUID, list[FeeReceipt]] = {sid: [] for sid in student_ids}
    history_by_student: dict[UUID, list[StudentFeeHistory]] = {sid: [] for sid in student_ids}
    non_billing_set: set[tuple[UUID | None, str]] = set()
    if student_ids:
        receipt_rows = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.student_id.in_(student_ids),
                    FeeReceipt.fee_month == fee_month,
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        for rcpt in receipt_rows:
            receipts_by_student[rcpt.student_id].append(rcpt)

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
                    NonBillingMonth.fee_month == fee_month,
                )
            )
        ).all()
        for nb_bid, nb_month in nb_rows:
            if isinstance(nb_month, str):
                non_billing_set.add((nb_bid, nb_month))

    ledger_items: list[FeeLedgerStudentItem] = []
    for stu, batch_name in student_rows:
        stu_receipts = receipts_by_student.get(stu.id, [])
        non_voided = [r for r in stu_receipts if r.status != "Voided"]
        if not non_voided and is_non_billing_month(
            non_billing_set, batch_id=stu.batch_id, fee_month=fee_month
        ):
            continue
        resolved_due = resolve_month_amount_due(
            history_by_student.get(stu.id, []),
            fee_month=fee_month,
            fallback_amount=stu.monthly_fee_amount,
        )
        if not non_voided and resolved_due is None:
            continue
        amount_due = _q(non_voided[0].amount_due if non_voided else (resolved_due or stu.monthly_fee_amount))
        total_paid = _q(sum((r.amount_paid for r in non_voided), Decimal("0.00")))
        total_discount = _q(
            sum(
                (getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00") for r in non_voided),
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

        if status_filter is not None and ledger_status != status_filter:
            continue

        overdue, due_date, _ = is_month_overdue(
            fee_month, stu.billing_cycle_day, balance_remaining, today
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
                        payment_mode=r.payment_mode,
                        transaction_ref_no=r.transaction_ref_no,
                        payment_date=r.payment_date,
                        status=r.status,
                        void_reason=r.void_reason,
                        created_at=r.created_at,
                    )
                    for r in stu_receipts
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
    batch_id: UUID | None,
    student_id: UUID | None,
    status_filter: str | None,
    payment_mode: str | None,
    search: str | None,
    page: int,
    page_size: int,
) -> FeeReceiptListResponse:
    """List fee receipts scoped to institute_id with multi-filter search (API-020)."""
    conditions = [FeeReceipt.institute_id == institute_id]
    if fee_month is not None:
        conditions.append(FeeReceipt.fee_month == fee_month)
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
        )
        .join(Student, FeeReceipt.student_id == Student.id)
        .join(Batch, FeeReceipt.batch_id == Batch.id)
        .where(*conditions)
        .order_by(FeeReceipt.payment_date.desc(), FeeReceipt.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()

    items = [
        FeeReceiptListItem(
            id=rcpt.id,
            receipt_no=rcpt.receipt_no,
            student_id=rcpt.student_id,
            student_code=student_code,
            student_name=student_name,
            batch_id=rcpt.batch_id,
            batch_name=batch_name,
            fee_month=rcpt.fee_month,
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
        for rcpt, student_code, student_name, batch_name in rows
    ]
    return FeeReceiptListResponse(items=items, total=total, page=page, page_size=page_size)


async def create_fee_receipt(
    db: AsyncSession, payload: FeeReceiptCreateRequest, actor: User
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

        batch = (
            await db.execute(select(Batch).where(Batch.id == student.batch_id))
        ).scalar_one()

        existing_valid = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.student_id == student.id,
                    FeeReceipt.fee_month == payload.fee_month,
                    FeeReceipt.status != "Voided",
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()

        if existing_valid:
            amount_due = _q(existing_valid[0].amount_due)
        else:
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
                fee_month=payload.fee_month,
                fallback_amount=student.monthly_fee_amount,
            )
            amount_due = _q(resolved if resolved is not None else student.monthly_fee_amount)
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
        paid_amount = _q(payload.amount_paid)
        discount_amount = _q(payload.discount_amount)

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
        receipt_no = f"RCPT-{payload.fee_month.replace('-', '')}-{int(seq_val):05d}"

        now = now_ist()
        receipt = FeeReceipt(
            institute_id=actor.institute_id,
            receipt_no=receipt_no,
            student_id=student.id,
            batch_id=student.batch_id,
            fee_month=payload.fee_month,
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
        await db.flush()

        institute = await get_institute_by_id(db, actor.institute_id)
        _, storage_key = generate_fee_receipt_pdf(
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
            persist_to_disk=True,
        )
        receipt.pdf_storage_key = storage_key
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="fee_receipt",
            entity_id=receipt.id,
            action="CREATE",
            metadata={
                "receipt_no": receipt.receipt_no,
                "student_id": str(receipt.student_id),
                "fee_month": receipt.fee_month,
                "amount_paid": str(receipt.amount_paid),
                "discount_amount": str(receipt.discount_amount),
                "status": receipt.status,
                "payment_mode": receipt.payment_mode,
            },
        )

    return FeeReceiptCreateResponse(
        id=receipt.id,
        receipt_no=receipt.receipt_no,
        student_id=receipt.student_id,
        student_code=student.student_code,
        student_name=student.full_name,
        batch_id=receipt.batch_id,
        batch_name=batch.batch_name,
        fee_month=receipt.fee_month,
        amount_due=receipt.amount_due,
        amount_paid=receipt.amount_paid,
        discount_amount=receipt.discount_amount,
        discount_reason=receipt.discount_reason,
        balance_remaining=balance_remaining,
        payment_mode=receipt.payment_mode,
        transaction_ref_no=receipt.transaction_ref_no,
        payment_date=receipt.payment_date,
        status=receipt.status,
        remarks=receipt.remarks,
        created_by=receipt.created_by,
        updated_by=receipt.updated_by,
        created_at=receipt.created_at,
        updated_at=receipt.updated_at,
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

        # Recompute remaining balance after voiding & refresh persisted PDF with VOID watermark
        batch = (
            await db.execute(select(Batch).where(Batch.id == receipt.batch_id))
        ).scalar_one()
        valid_receipts = (
            await db.execute(
                select(FeeReceipt).where(
                    FeeReceipt.student_id == receipt.student_id,
                    FeeReceipt.fee_month == receipt.fee_month,
                    FeeReceipt.status != "Voided",
                )
            )
        ).scalars().all()
        amount_due = _q(valid_receipts[0].amount_due if valid_receipts else student.monthly_fee_amount)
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

        institute = await get_institute_by_id(db, actor.institute_id)
        _, storage_key = generate_fee_receipt_pdf(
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
            persist_to_disk=True,
        )
        receipt.pdf_storage_key = storage_key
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
        status=receipt.status,
        void_reason=receipt.void_reason,
        voided_by=receipt.voided_by,
        voided_at=receipt.voided_at,
        updated_by=receipt.updated_by,
        updated_at=receipt.updated_at,
    )


async def get_fee_receipt_pdf(
    db: AsyncSession, receipt_id: UUID, *, institute_id: UUID
) -> tuple[bytes, str]:
    """Generate and return PDF bytes + receipt_no scoped to institute_id (API-026)."""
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

    valid_receipts = (
        await db.execute(
            select(FeeReceipt).where(
                FeeReceipt.student_id == receipt.student_id,
                FeeReceipt.fee_month == receipt.fee_month,
                FeeReceipt.status != "Voided",
            )
        )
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
        amount_due=receipt.amount_due,
        amount_paid=receipt.amount_paid,
        balance_remaining=balance_remaining,
        payment_mode=receipt.payment_mode,
        transaction_ref_no=receipt.transaction_ref_no,
        payment_date=receipt.payment_date.isoformat(),
        status_value=receipt.status,
        remarks=receipt.remarks,
        discount_amount=_q(getattr(receipt, "discount_amount", Decimal("0.00")) or Decimal("0.00")),
        discount_reason=getattr(receipt, "discount_reason", None),
        void_reason=receipt.void_reason,
        persist_to_disk=False,
    )
    return pdf_bytes, receipt.receipt_no


async def get_fee_reminder_link(
    db: AsyncSession, *, institute_id: UUID, student_id: UUID, fee_month: str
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

    valid_receipts = (
        await db.execute(
            select(FeeReceipt).where(
                FeeReceipt.student_id == student.id,
                FeeReceipt.fee_month == fee_month,
                FeeReceipt.status != "Voided",
            )
        )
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
        if resolved_due is None:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No remaining balance due for this student and fee_month.",
                error_code="NO_BALANCE_DUE",
            )
        amount_due = _q(resolved_due)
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
        f"({student.student_code}) for {fee_month}: Pending amount is INR {pending_amount:,.2f}. "
        f"Please pay via UPI ID: {institute.upi_id}."
    )
    whatsapp_url = build_whatsapp_url(student.parent_whatsapp, message)

    return FeeReminderLinkResponse(
        student_id=student.id,
        student_name=student.full_name,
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
            select(Student, Batch.batch_name)
            .join(Batch, Student.batch_id == Batch.id)
            .where(*conditions)
            .order_by(Student.student_code.asc(), Student.full_name.asc())
        )
    ).all()

    student_ids = [stu.id for stu, _ in student_rows]
    receipts_by_stu_month: dict[tuple[UUID, str], list[FeeReceipt]] = defaultdict(list)
    history_by_student: dict[UUID, list[StudentFeeHistory]] = defaultdict(list)
    non_billing_set: set[tuple[UUID | None, str]] = set()
    if student_ids:
        receipt_rows = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.institute_id == institute_id,
                    FeeReceipt.student_id.in_(student_ids),
                    FeeReceipt.fee_month < before_month,
                    FeeReceipt.status != "Voided",
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        for rcpt in receipt_rows:
            receipts_by_stu_month[(rcpt.student_id, rcpt.fee_month)].append(rcpt)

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
    for stu, batch_name in student_rows:
        overdue_months: list[str] = []
        stu_prior_due = Decimal("0.00")
        stu_hist = history_by_student.get(stu.id, [])
        for m_str in iter_months_inclusive(stu.enrollment_date, max_prior_month):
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
            amt_due = _q(rcpts[0].amount_due if rcpts else (resolved_due or stu.monthly_fee_amount))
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
