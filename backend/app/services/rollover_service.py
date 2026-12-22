"""Service layer for student fee history, non-billing months, and academic year rollover (API-050..API-054)."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID

from fastapi import status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import iter_months_inclusive, normalize_whitespace, now_ist
from app.models.batch import Batch
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.non_billing_month import NonBillingMonth
from app.models.rollover import RolloverRun, StudentPromotion
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.teacher_assignment import TeacherClassAssignment
from app.models.user import User
from app.schemas.rollover import (
    NonBillingMonthItem,
    NonBillingMonthsListResponse,
    NonBillingMonthsReplaceRequest,
    NonBillingMonthsReplaceResponse,
    RolloverActionType,
    RolloverBatchArchiveItem,
    RolloverCarriedBalanceItem,
    RolloverExecuteRequest,
    RolloverExecuteResponse,
    RolloverFeeChangeItem,
    RolloverPreviewRequest,
    RolloverPreviewResponse,
    RolloverPromotionSummary,
    RolloverRunInfo,
    RolloverSummary,
    StudentFeeHistoryItem,
    StudentFeeHistoryResponse,
)
from app.services.audit_service import add_audit_log
from app.services.fee_history_service import (
    is_non_billing_month,
    month_first_day,
    resolve_month_amount_due,
)

TWO_PLACES = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES)


async def get_student_fee_history(
    db: AsyncSession, student_id: UUID, *, institute_id: UUID
) -> StudentFeeHistoryResponse:
    """Return chronological student_fee_history rows scoped to institute_id (API-050)."""
    stu = (
        await db.execute(
            select(Student.id).where(Student.id == student_id, Student.institute_id == institute_id)
        )
    ).scalar_one_or_none()
    if stu is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found.",
            error_code="STUDENT_NOT_FOUND",
        )

    rows = (
        await db.execute(
            select(StudentFeeHistory, Batch.batch_name, Batch.academic_year)
            .join(Batch, StudentFeeHistory.batch_id == Batch.id)
            .where(
                StudentFeeHistory.institute_id == institute_id,
                StudentFeeHistory.student_id == student_id,
            )
            .order_by(StudentFeeHistory.effective_from.asc())
        )
    ).all()

    items = [
        StudentFeeHistoryItem(
            id=row[0].id,
            student_id=row[0].student_id,
            batch_id=row[0].batch_id,
            batch_name=row[1],
            batch_academic_year=row[2] if len(row) > 2 else None,
            monthly_fee_amount=row[0].monthly_fee_amount,
            effective_from=row[0].effective_from,
            effective_to=row[0].effective_to,
            reason=row[0].reason,
            created_by=row[0].created_by,
            created_at=row[0].created_at,
        )
        for row in rows
    ]
    return StudentFeeHistoryResponse(student_id=student_id, items=items)


async def list_non_billing_months(
    db: AsyncSession,
    *,
    institute_id: UUID,
    academic_year: str | None = None,
    batch_id: UUID | None = None,
) -> NonBillingMonthsListResponse:
    """List institute-scoped non-billing months with optional filters (API-051)."""
    conditions = [NonBillingMonth.institute_id == institute_id]
    if academic_year is not None:
        conditions.append(NonBillingMonth.academic_year == academic_year)
    if batch_id is not None:
        conditions.append(NonBillingMonth.batch_id == batch_id)

    rows = (
        await db.execute(
            select(NonBillingMonth, Batch.batch_name)
            .outerjoin(Batch, NonBillingMonth.batch_id == Batch.id)
            .where(*conditions)
            .order_by(NonBillingMonth.fee_month.asc())
        )
    ).all()

    items = [
        NonBillingMonthItem(
            id=nb.id,
            batch_id=nb.batch_id,
            batch_name=batch_name,
            academic_year=nb.academic_year,
            fee_month=nb.fee_month.strip(),
            created_by=nb.created_by,
            created_at=nb.created_at,
        )
        for nb, batch_name in rows
    ]
    return NonBillingMonthsListResponse(items=items)


async def replace_non_billing_months(
    db: AsyncSession,
    payload: NonBillingMonthsReplaceRequest,
    actor: User,
) -> NonBillingMonthsReplaceResponse:
    """Atomically replace non-billing months for (institute_id, academic_year, batch_id) (API-052)."""
    # Close implicit read-only transaction from the idempotency check before beginning writes
    await db.rollback()

    now = now_ist()
    try:
        async with db.begin():
            if payload.batch_id is not None:
                batch_exists = (
                    await db.execute(
                        select(Batch.id).where(
                            Batch.id == payload.batch_id,
                            Batch.institute_id == actor.institute_id,
                        )
                    )
                ).scalar_one_or_none()
                if batch_exists is None:
                    raise AppException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Batch not found.",
                        error_code="BATCH_NOT_FOUND",
                    )

            del_conditions = [
                NonBillingMonth.institute_id == actor.institute_id,
                NonBillingMonth.academic_year == payload.academic_year,
            ]
            if payload.batch_id is None:
                del_conditions.append(NonBillingMonth.batch_id.is_(None))
            else:
                del_conditions.append(NonBillingMonth.batch_id == payload.batch_id)

            await db.execute(delete(NonBillingMonth).where(*del_conditions))

            for month_str in payload.fee_months:
                db.add(
                    NonBillingMonth(
                        institute_id=actor.institute_id,
                        batch_id=payload.batch_id,
                        academic_year=payload.academic_year,
                        fee_month=month_str,
                        created_by=actor.id,
                        created_at=now,
                    )
                )

            await db.flush()
            assert actor.institute_id is not None
            add_audit_log(
                db,
                actor=actor,
                entity_type="non_billing_month",
                entity_id=payload.batch_id or actor.institute_id,
                action="UPDATE",
                metadata={
                    "academic_year": payload.academic_year,
                    "batch_id": str(payload.batch_id) if payload.batch_id else None,
                    "fee_months": payload.fee_months,
                    "updated_count": len(payload.fee_months),
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate non-billing month conflict.",
            error_code="NON_BILLING_MONTH_CONFLICT",
        ) from exc

    return NonBillingMonthsReplaceResponse(
        academic_year=payload.academic_year,
        batch_id=payload.batch_id,
        fee_months=payload.fee_months,
        updated_count=len(payload.fee_months),
    )


def _validate_rollover_years(from_year: str, to_year: str) -> None:
    if from_year == to_year:
        raise AppException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="from_academic_year and to_academic_year must be different.",
            error_code="INVALID_ROLLOVER_CONFIG",
        )


async def preview_rollover(
    db: AsyncSession,
    payload: RolloverPreviewRequest,
    *,
    institute_id: UUID,
) -> RolloverPreviewResponse:
    """Dry-run academic year rollover preview with zero database mutations (API-053)."""
    _validate_rollover_years(payload.from_academic_year, payload.to_academic_year)

    batch_rows = (
        await db.execute(select(Batch).where(Batch.institute_id == institute_id))
    ).scalars().all()
    batch_map = {b.id: b for b in batch_rows}
    mapping_by_from = {m.from_batch_id: m for m in payload.batch_mappings}

    for bm in payload.batch_mappings:
        if bm.from_batch_id not in batch_map:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid source batch in batch_mappings.",
                error_code="INVALID_ROLLOVER_CONFIG",
            )
        if bm.to_batch_id is not None and bm.to_batch_id not in batch_map:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid target batch in batch_mappings.",
                error_code="INVALID_ROLLOVER_CONFIG",
            )

    student_ids = [sa.student_id for sa in payload.student_actions]
    students_by_id: dict[UUID, Student] = {}
    if student_ids:
        stu_rows = (
            await db.execute(
                select(Student).where(
                    Student.institute_id == institute_id,
                    Student.id.in_(student_ids),
                )
            )
        ).scalars().all()
        students_by_id = {s.id: s for s in stu_rows}

    for sa_item in payload.student_actions:
        if sa_item.student_id not in students_by_id:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid student_id in student_actions.",
                error_code="INVALID_ROLLOVER_CONFIG",
            )
        if sa_item.to_batch_id is not None and sa_item.to_batch_id not in batch_map:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid target batch_id in student_actions.",
                error_code="INVALID_ROLLOVER_CONFIG",
            )

    has_zero_fee = any(
        bm.new_default_monthly_fee is not None and bm.new_default_monthly_fee <= Decimal("0.00")
        for bm in payload.batch_mappings
    ) or any(
        sa.new_monthly_fee_amount is not None and sa.new_monthly_fee_amount <= Decimal("0.00")
        for sa in payload.student_actions
    )
    if has_zero_fee:
        inst_type = (
            await db.execute(select(Institute.institute_type).where(Institute.id == institute_id))
        ).scalar_one_or_none()
        if inst_type != "school":
            raise AppException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Monthly fee must be greater than 0 in tuition mode.",
                error_code="VALIDATION_ERROR",
            )

    # Fetch non-billing months, fee history, and non-voided receipts prior to first_billable_month
    nb_rows = (
        await db.execute(
            select(NonBillingMonth.batch_id, NonBillingMonth.fee_month).where(
                NonBillingMonth.institute_id == institute_id,
                NonBillingMonth.fee_month < payload.first_billable_month,
            )
        )
    ).all()
    non_billing_set = {
        (nb_bid, nb_month) for nb_bid, nb_month in nb_rows if isinstance(nb_month, str)
    }

    hist_by_student: dict[UUID, list[StudentFeeHistory]] = defaultdict(list)
    receipts_by_stu_month: dict[tuple[UUID, str], list[FeeReceipt]] = defaultdict(list)
    if student_ids:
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
            hist_by_student[hr.student_id].append(hr)

        rcpt_rows = (
            await db.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.institute_id == institute_id,
                    FeeReceipt.student_id.in_(student_ids),
                    FeeReceipt.fee_month < payload.first_billable_month,
                    FeeReceipt.status != "Voided",
                )
                .order_by(FeeReceipt.created_at.asc())
            )
        ).scalars().all()
        for rcpt in rcpt_rows:
            receipts_by_stu_month[(rcpt.student_id, rcpt.fee_month)].append(rcpt)

    first_day = month_first_day(payload.first_billable_month)
    prev_month_end = first_day - timedelta(days=1)
    max_prior_month = f"{prev_month_end.year:04d}-{prev_month_end.month:02d}"

    counts = {"promote": 0, "retain": 0, "graduate": 0, "dropout": 0}
    fee_changes: list[RolloverFeeChangeItem] = []
    carried_balances: list[RolloverCarriedBalanceItem] = []
    leaving_per_batch: dict[UUID, int] = defaultdict(int)
    entering_per_batch: dict[UUID, int] = defaultdict(int)

    for sa_item in payload.student_actions:
        stu = students_by_id[sa_item.student_id]
        counts[sa_item.action] += 1
        bm = mapping_by_from.get(stu.batch_id)

        if sa_item.action in ("graduate", "dropout"):
            to_fee = None
            leaving_per_batch[stu.batch_id] += 1
        else:
            target_batch_id = sa_item.to_batch_id or (bm.to_batch_id if bm else None) or stu.batch_id
            if target_batch_id != stu.batch_id:
                leaving_per_batch[stu.batch_id] += 1
                entering_per_batch[target_batch_id] += 1
            if sa_item.new_monthly_fee_amount is not None:
                to_fee = _q(sa_item.new_monthly_fee_amount)
            elif bm is not None and bm.new_default_monthly_fee is not None:
                to_fee = _q(bm.new_default_monthly_fee)
            elif target_batch_id in batch_map and target_batch_id != stu.batch_id:
                to_fee = _q(batch_map[target_batch_id].default_monthly_fee)
            else:
                to_fee = _q(stu.monthly_fee_amount)

        if to_fee != _q(stu.monthly_fee_amount):
            fee_changes.append(
                RolloverFeeChangeItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    full_name=stu.full_name,
                    from_fee=_q(stu.monthly_fee_amount),
                    to_fee=to_fee,
                    action=sa_item.action,
                )
            )

        if stu.enrollment_date <= prev_month_end:
            overdue_months: list[str] = []
            unpaid_total = Decimal("0.00")
            stu_hist = hist_by_student.get(stu.id, [])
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
                    unpaid_total += bal
            if unpaid_total > Decimal("0.00"):
                carried_balances.append(
                    RolloverCarriedBalanceItem(
                        student_id=stu.id,
                        student_code=stu.student_code,
                        full_name=stu.full_name,
                        unpaid_amount=_q(unpaid_total),
                        overdue_months=overdue_months,
                    )
                )

    # Determine batches to archive
    active_counts_rows = (
        await db.execute(
            select(Student.batch_id, func.count(Student.id))
            .where(Student.institute_id == institute_id, Student.status == "Active")
            .group_by(Student.batch_id)
        )
    ).all()
    active_counts = {bid: int(cnt) for bid, cnt in active_counts_rows}

    batches_to_archive: list[RolloverBatchArchiveItem] = []
    for bm in payload.batch_mappings:
        if bm.archive_source_batch:
            remaining = (
                active_counts.get(bm.from_batch_id, 0)
                - leaving_per_batch.get(bm.from_batch_id, 0)
                + entering_per_batch.get(bm.from_batch_id, 0)
            )
            if remaining <= 0 and bm.from_batch_id in batch_map:
                batches_to_archive.append(
                    RolloverBatchArchiveItem(
                        batch_id=bm.from_batch_id,
                        batch_name=batch_map[bm.from_batch_id].batch_name,
                    )
                )

    return RolloverPreviewResponse(
        from_academic_year=payload.from_academic_year,
        to_academic_year=payload.to_academic_year,
        first_billable_month=payload.first_billable_month,
        summary=RolloverSummary(
            promote_count=counts["promote"],
            retain_count=counts["retain"],
            graduate_count=counts["graduate"],
            dropout_count=counts["dropout"],
            total_students=len(payload.student_actions),
        ),
        fee_changes=fee_changes,
        carried_unpaid_balances=carried_balances,
        batches_to_archive=batches_to_archive,
    )


async def execute_rollover(
    db: AsyncSession,
    payload: RolloverExecuteRequest,
    actor: User,
) -> RolloverExecuteResponse:
    """Chunked, idempotent academic year rollover execution (API-054)."""
    _validate_rollover_years(payload.from_academic_year, payload.to_academic_year)

    # 1. Idempotency check
    existing_run = (
        await db.execute(
            select(RolloverRun).where(
                RolloverRun.institute_id == actor.institute_id,
                RolloverRun.idempotency_key == payload.idempotency_key,
            )
        )
    ).scalar_one_or_none()
    if existing_run is not None:
        if existing_run.status == "completed":
            promos = (
                await db.execute(
                    select(StudentPromotion.action).where(StudentPromotion.run_id == existing_run.id)
                )
            ).scalars().all()
            counts = {"promote": 0, "retain": 0, "graduate": 0, "dropout": 0}
            for act in promos:
                if act in counts:
                    counts[act] += 1
            return RolloverExecuteResponse(
                run=RolloverRunInfo(
                    id=existing_run.id,
                    institute_id=existing_run.institute_id,
                    from_academic_year=existing_run.from_academic_year,
                    to_academic_year=existing_run.to_academic_year,
                    idempotency_key=existing_run.idempotency_key,
                    status="completed",
                    created_by=existing_run.created_by,
                    created_at=existing_run.created_at,
                    completed_at=existing_run.completed_at,
                ),
                promotion_summary=RolloverPromotionSummary(
                    promote_count=counts["promote"],
                    retain_count=counts["retain"],
                    graduate_count=counts["graduate"],
                    dropout_count=counts["dropout"],
                    total_processed=len(promos),
                ),
            )
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Rollover with idempotency_key '{payload.idempotency_key}' is {existing_run.status}.",
            error_code="ROLLOVER_CONFLICT",
        )

    # Close implicit read-only transaction from the idempotency check before beginning writes
    await db.rollback()

    now = now_ist()
    first_day = month_first_day(payload.first_billable_month)
    close_day = first_day - timedelta(days=1)

    # 2. Pre-validate ALL batch_mappings and student_actions BEFORE creating any new_batch or RolloverRun(status='running')
    try:
        async with db.begin():
            batch_rows = (
                await db.execute(
                    select(Batch).where(Batch.institute_id == actor.institute_id).with_for_update()
                )
            ).scalars().all()
            batch_map = {b.id: b for b in batch_rows}
            mapping_by_from = {m.from_batch_id: m for m in payload.batch_mappings}

            for bm in payload.batch_mappings:
                if bm.from_batch_id not in batch_map:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid source batch in batch_mappings.",
                        error_code="INVALID_ROLLOVER_CONFIG",
                    )
                if bm.to_batch_id is not None and bm.to_batch_id not in batch_map:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid target batch in batch_mappings.",
                        error_code="INVALID_ROLLOVER_CONFIG",
                    )

            all_student_ids = [sa.student_id for sa in payload.student_actions]
            valid_student_ids: set[UUID] = set()
            stu_pre_map: dict[UUID, Student] = {}
            if all_student_ids:
                stu_pre_rows = (
                    await db.execute(
                        select(Student).where(
                            Student.institute_id == actor.institute_id,
                            Student.id.in_(all_student_ids),
                        )
                    )
                ).scalars().all()
                for s in stu_pre_rows:
                    if hasattr(s, "id"):
                        valid_student_ids.add(s.id)
                        stu_pre_map[s.id] = s
                    else:
                        valid_student_ids.add(cast(UUID, s))

            for sa_item in payload.student_actions:
                if sa_item.student_id not in valid_student_ids:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid student_id in student_actions.",
                        error_code="INVALID_ROLLOVER_CONFIG",
                    )
                if sa_item.to_batch_id is not None and sa_item.to_batch_id not in batch_map:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid target batch_id in student_actions.",
                        error_code="INVALID_ROLLOVER_CONFIG",
                    )

            active_mapped_from_batches = {
                stu_pre_map[sa.student_id].batch_id
                for sa in payload.student_actions
                if sa.action in ("promote", "retain")
                and sa.to_batch_id is None
                and sa.student_id in stu_pre_map
                and hasattr(stu_pre_map[sa.student_id], "batch_id")
            }

            resolved_target_batches: dict[UUID, UUID] = {}
            for bm in payload.batch_mappings:
                if bm.to_batch_id is not None:
                    resolved_target_batches[bm.from_batch_id] = bm.to_batch_id
                elif (
                    bm.new_batch_name
                    and bm.new_batch_name.strip()
                    and bm.from_batch_id in active_mapped_from_batches
                ):
                    src_batch = batch_map[bm.from_batch_id]
                    new_batch = Batch(
                        institute_id=actor.institute_id,
                        batch_name=normalize_whitespace(bm.new_batch_name),
                        schedule_description=src_batch.schedule_description,
                        default_monthly_fee=_q(
                            bm.new_default_monthly_fee or src_batch.default_monthly_fee
                        ),
                        is_active=True,
                        academic_year=payload.to_academic_year,
                        created_by=actor.id,
                        updated_by=actor.id,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(new_batch)
                    await db.flush()
                    batch_map[new_batch.id] = new_batch
                    resolved_target_batches[bm.from_batch_id] = new_batch.id
                else:
                    resolved_target_batches[bm.from_batch_id] = bm.from_batch_id

            run = RolloverRun(
                institute_id=actor.institute_id,
                from_academic_year=payload.from_academic_year,
                to_academic_year=payload.to_academic_year,
                idempotency_key=payload.idempotency_key,
                status="running",
                options={"first_billable_month": payload.first_billable_month},
                created_by=actor.id,
                created_at=now,
                completed_at=None,
            )
            db.add(run)
            await db.flush()
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Rollover with this idempotency_key already exists.",
            error_code="ROLLOVER_CONFLICT",
        ) from exc

    # 3. Chunked per-batch transactions acquiring FOR UPDATE locks in deterministic sorted student_id order
    counts = {"promote": 0, "retain": 0, "graduate": 0, "dropout": 0}
    actions_sorted = sorted(payload.student_actions, key=lambda a: str(a.student_id))
    chunk_size = 50
    try:
        for idx in range(0, len(actions_sorted), chunk_size):
            chunk = actions_sorted[idx : idx + chunk_size]
            chunk_ids = [a.student_id for a in chunk]
            async with db.begin():
                stu_rows = (
                    await db.execute(
                        select(Student)
                        .where(
                            Student.institute_id == actor.institute_id,
                            Student.id.in_(chunk_ids),
                        )
                        .order_by(Student.id.asc())
                        .with_for_update()
                    )
                ).scalars().all()
                stu_map = {s.id: s for s in stu_rows}

                open_hist_rows = (
                    await db.execute(
                        select(StudentFeeHistory)
                        .where(
                            StudentFeeHistory.institute_id == actor.institute_id,
                            StudentFeeHistory.student_id.in_(chunk_ids),
                            StudentFeeHistory.effective_to.is_(None),
                        )
                        .order_by(StudentFeeHistory.student_id.asc())
                        .with_for_update()
                    )
                ).scalars().all()
                open_hist_map = {h.student_id: h for h in open_hist_rows}

                for sa_item in chunk:
                    stu = stu_map.get(sa_item.student_id)
                    if stu is None:
                        raise AppException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Invalid student_id in student_actions.",
                            error_code="INVALID_ROLLOVER_CONFIG",
                        )

                    from_batch_id = stu.batch_id
                    from_fee = _q(stu.monthly_fee_amount)
                    bm = mapping_by_from.get(from_batch_id)
                    counts[sa_item.action] += 1

                    if sa_item.action in ("graduate", "dropout"):
                        to_batch_id: UUID | None = None
                        to_fee: Decimal | None = None
                        stu.status = "Inactive"
                        open_hist = open_hist_map.get(stu.id)
                        if open_hist is not None and open_hist.effective_from <= close_day:
                            open_hist.effective_to = close_day
                    else:
                        target_bid = (
                            sa_item.to_batch_id
                            or resolved_target_batches.get(from_batch_id)
                            or from_batch_id
                        )
                        if target_bid not in batch_map:
                            raise AppException(
                                status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Invalid target batch_id in student_actions.",
                                error_code="INVALID_ROLLOVER_CONFIG",
                            )
                        to_batch_id = target_bid
                        if sa_item.new_monthly_fee_amount is not None:
                            to_fee = _q(sa_item.new_monthly_fee_amount)
                        elif bm is not None and bm.new_default_monthly_fee is not None:
                            to_fee = _q(bm.new_default_monthly_fee)
                        elif target_bid != from_batch_id:
                            to_fee = _q(batch_map[target_bid].default_monthly_fee)
                        else:
                            to_fee = from_fee

                        stu.batch_id = target_bid
                        stu.monthly_fee_amount = to_fee
                        stu.updated_by = actor.id
                        stu.updated_at = now

                        if to_fee != from_fee or target_bid != from_batch_id:
                            open_hist = open_hist_map.get(stu.id)
                            reason_text = (
                                normalize_whitespace(sa_item.reason)
                                if sa_item.reason and sa_item.reason.strip()
                                else f"Academic rollover {payload.to_academic_year}"
                            )
                            if open_hist is not None:
                                if open_hist.effective_from >= first_day:
                                    open_hist.monthly_fee_amount = to_fee
                                    open_hist.batch_id = target_bid
                                    open_hist.reason = reason_text
                                else:
                                    open_hist.effective_to = close_day
                                    await db.flush()
                                    db.add(
                                        StudentFeeHistory(
                                            institute_id=actor.institute_id,
                                            student_id=stu.id,
                                            batch_id=target_bid,
                                            monthly_fee_amount=to_fee,
                                            effective_from=first_day,
                                            effective_to=None,
                                            reason=reason_text,
                                            created_by=actor.id,
                                            created_at=now,
                                        )
                                    )
                            else:
                                db.add(
                                    StudentFeeHistory(
                                        institute_id=actor.institute_id,
                                        student_id=stu.id,
                                        batch_id=target_bid,
                                        monthly_fee_amount=to_fee,
                                        effective_from=first_day,
                                        effective_to=None,
                                        reason=reason_text,
                                        created_by=actor.id,
                                        created_at=now,
                                    )
                                )

                    db.add(
                        StudentPromotion(
                            run_id=run.id,
                            institute_id=actor.institute_id,
                            student_id=stu.id,
                            from_batch_id=from_batch_id,
                            to_batch_id=to_batch_id,
                            action=sa_item.action,
                            from_fee=from_fee,
                            to_fee=to_fee,
                            created_at=now,
                        )
                    )

        # 4. Archive empty source batches if requested, mark run completed, and write audit_logs
        completed_at = now_ist()
        async with db.begin():
            for bm in payload.batch_mappings:
                if bm.archive_source_batch:
                    remaining_active = (
                        await db.execute(
                            select(func.count(Student.id)).where(
                                Student.institute_id == actor.institute_id,
                                Student.batch_id == bm.from_batch_id,
                                Student.status == "Active",
                            )
                        )
                    ).scalar_one()
                    if remaining_active == 0:
                        src_b = (
                            await db.execute(
                                select(Batch).where(
                                    Batch.id == bm.from_batch_id,
                                    Batch.institute_id == actor.institute_id,
                                )
                            )
                        ).scalar_one_or_none()
                        if src_b is not None:
                            src_b.is_active = False
                            src_b.updated_by = actor.id
                            src_b.updated_at = completed_at

            if payload.copy_teachers:
                for bm in payload.batch_mappings:
                    target_bid = resolved_target_batches.get(bm.from_batch_id)
                    if target_bid is None or target_bid == bm.from_batch_id:
                        continue
                    src_assignments = (
                        await db.execute(
                            select(TeacherClassAssignment).where(
                                TeacherClassAssignment.institute_id == actor.institute_id,
                                TeacherClassAssignment.batch_id == bm.from_batch_id,
                            )
                        )
                    ).scalars().all()
                    for tca in src_assignments:
                        already_assigned = (
                            await db.execute(
                                select(TeacherClassAssignment.id).where(
                                    TeacherClassAssignment.institute_id == actor.institute_id,
                                    TeacherClassAssignment.user_id == tca.user_id,
                                    TeacherClassAssignment.batch_id == target_bid,
                                )
                            )
                        ).scalar_one_or_none()
                        if already_assigned is not None:
                            continue
                        teacher_obj = (
                            await db.execute(
                                select(User).where(
                                    User.id == tca.user_id,
                                    User.institute_id == actor.institute_id,
                                )
                            )
                        ).scalar_one_or_none()
                        if teacher_obj is None:
                            continue
                        if not teacher_obj.allow_multiple_classes:
                            existing_count = (
                                await db.execute(
                                    select(func.count(TeacherClassAssignment.id)).where(
                                        TeacherClassAssignment.institute_id == actor.institute_id,
                                        TeacherClassAssignment.user_id == tca.user_id,
                                    )
                                )
                            ).scalar_one()
                            if existing_count >= 1:
                                continue
                        db.add(
                            TeacherClassAssignment(
                                institute_id=actor.institute_id,
                                user_id=tca.user_id,
                                batch_id=target_bid,
                                is_primary=tca.is_primary,
                                created_by=actor.id,
                                created_at=completed_at,
                            )
                        )

            db_run = (
                await db.execute(select(RolloverRun).where(RolloverRun.id == run.id).with_for_update())
            ).scalar_one_or_none() or run
            db_run.status = "completed"
            db_run.completed_at = completed_at

            add_audit_log(
                db,
                actor=actor,
                entity_type="rollover_run",
                entity_id=db_run.id,
                action="CREATE",
                metadata={
                    "from_academic_year": payload.from_academic_year,
                    "to_academic_year": payload.to_academic_year,
                    "total_processed": len(actions_sorted),
                    "counts": counts,
                },
            )
    except Exception:
        await db.rollback()
        async with db.begin():
            failed_run = (
                await db.execute(select(RolloverRun).where(RolloverRun.id == run.id).with_for_update())
            ).scalar_one_or_none() or run
            failed_run.status = "failed"
        raise

    return RolloverExecuteResponse(
        run=RolloverRunInfo(
            id=db_run.id,
            institute_id=db_run.institute_id,
            from_academic_year=db_run.from_academic_year,
            to_academic_year=db_run.to_academic_year,
            idempotency_key=db_run.idempotency_key,
            status="completed",
            created_by=db_run.created_by,
            created_at=db_run.created_at,
            completed_at=db_run.completed_at,
        ),
        promotion_summary=RolloverPromotionSummary(
            promote_count=counts["promote"],
            retain_count=counts["retain"],
            graduate_count=counts["graduate"],
            dropout_count=counts["dropout"],
            total_processed=len(actions_sorted),
        ),
    )
