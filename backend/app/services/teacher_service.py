"""Service layer for teacher class assignments, fee-head permissions, handover summary, and teacher portal (API-062..API-068)."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import cast
from uuid import UUID

from fastapi import status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import escape_ilike, ist_day_bounds_to_utc, now_ist, today_ist
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.student_fee_override import StudentFeeOverride
from app.models.teacher_assignment import TeacherClassAssignment, TeacherFeeHeadPermission
from app.models.user import User
from app.schemas.common import InstituteType, StudentStatusType
from app.schemas.v3 import (
    HandoverByPaymentMode,
    HandoverSummaryResponse,
    TeacherAssignedClassItem,
    TeacherClassesReplaceRequest,
    TeacherClassesReplaceResponse,
    TeacherClassesResponse,
    TeacherClassItem,
    TeacherClassReplacedItem,
    TeacherDashboardResponse,
    TeacherFeeHeadPermItem,
    TeacherFeeHeadPermsReplaceRequest,
    TeacherFeeHeadPermsReplaceResponse,
    TeacherFeeHeadPermsResponse,
    TeacherPermittedFeeBalance,
    TeacherStudentItem,
    TeacherStudentListResponse,
)
from app.services.audit_service import add_audit_log
from app.services.fee_history_service import month_first_day

TWO_PLACES = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES)


async def _get_teacher_user(
    db: AsyncSession, *, user_id: UUID, institute_id: UUID
) -> User:
    teacher = (
        await db.execute(
            select(User).where(
                User.id == user_id,
                User.institute_id == institute_id,
                User.role == "teacher",
            )
        )
    ).scalar_one_or_none()
    if teacher is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Teacher user not found.",
            error_code="TEACHER_NOT_FOUND",
        )
    return teacher


async def get_teacher_classes(
    db: AsyncSession, *, user_id: UUID, actor: User
) -> TeacherClassesResponse:
    """List teacher_class_assignments for a teacher user (API-062)."""
    if actor.role == "teacher" and actor.id != user_id:
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Teachers may only view their own class assignments.",
            error_code="FORBIDDEN",
        )
    assert actor.institute_id is not None
    teacher = await _get_teacher_user(db, user_id=user_id, institute_id=actor.institute_id)

    rows = (
        await db.execute(
            select(TeacherClassAssignment, Batch.batch_name, Batch.is_active, Batch.academic_year)
            .join(Batch, TeacherClassAssignment.batch_id == Batch.id)
            .where(
                TeacherClassAssignment.institute_id == actor.institute_id,
                TeacherClassAssignment.user_id == teacher.id,
            )
            .order_by(TeacherClassAssignment.is_primary.desc(), Batch.batch_name.asc())
        )
    ).all()

    return TeacherClassesResponse(
        user_id=teacher.id,
        allow_multiple_classes=getattr(teacher, "allow_multiple_classes", False),
        items=[
            TeacherClassItem(
                id=tca.id,
                batch_id=tca.batch_id,
                batch_name=row[1],
                batch_academic_year=row[3] if len(row) > 3 else None,
                is_primary=tca.is_primary,
                is_active=row[2],
                created_at=tca.created_at,
            )
            for row in rows
            for tca in (row[0],)
        ],
    )


async def replace_teacher_classes(
    db: AsyncSession,
    *,
    user_id: UUID,
    payload: TeacherClassesReplaceRequest,
    actor: User,
) -> TeacherClassesReplaceResponse:
    """Atomically replace a teacher's class assignments enforcing allow_multiple_classes & single is_primary (API-063)."""
    primary_count = sum(1 for a in payload.assignments if a.is_primary)
    if primary_count > 1:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At most one class assignment may be marked is_primary=true.",
            error_code="MULTIPLE_PRIMARY_CLASSES",
        )

    batch_ids = [a.batch_id for a in payload.assignments]
    if len(set(batch_ids)) != len(batch_ids):
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Duplicate batch_id in assignments.",
            error_code="DUPLICATE_BATCH_ASSIGNMENT",
        )

    now = now_ist()
    async with db.begin():
        teacher = (
            await db.execute(
                select(User)
                .where(
                    User.id == user_id,
                    User.institute_id == actor.institute_id,
                    User.role == "teacher",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if teacher is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Teacher user not found.",
                error_code="TEACHER_NOT_FOUND",
            )

        if not getattr(teacher, "allow_multiple_classes", False) and len(payload.assignments) >= 2:
            raise AppException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Teacher allow_multiple_classes is false; at most 1 class may be assigned.",
                error_code="MULTIPLE_CLASSES_NOT_ALLOWED",
            )

        batch_map: dict[UUID, Batch] = {}
        if batch_ids:
            batches = (
                await db.execute(
                    select(Batch).where(
                        Batch.institute_id == actor.institute_id,
                        Batch.id.in_(batch_ids),
                    )
                )
            ).scalars().all()
            batch_map = {b.id: b for b in batches}
            if len(batch_map) != len(batch_ids):
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Batch not found.",
                    error_code="BATCH_NOT_FOUND",
                )

        existing = (
            await db.execute(
                select(TeacherClassAssignment).where(
                    TeacherClassAssignment.institute_id == actor.institute_id,
                    TeacherClassAssignment.user_id == teacher.id,
                )
            )
        ).scalars().all()
        old_batch_ids = {e.batch_id for e in existing}
        new_batch_ids = set(batch_ids)

        await db.execute(
            delete(TeacherClassAssignment).where(
                TeacherClassAssignment.institute_id == actor.institute_id,
                TeacherClassAssignment.user_id == teacher.id,
            )
        )

        created_rows: list[TeacherClassAssignment] = []
        for item in payload.assignments:
            row = TeacherClassAssignment(
                institute_id=actor.institute_id,
                user_id=teacher.id,
                batch_id=item.batch_id,
                is_primary=item.is_primary,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            created_rows.append(row)
        await db.flush()

        for bid in sorted(new_batch_ids - old_batch_ids, key=str):
            add_audit_log(
                db,
                actor=actor,
                entity_type="teacher_class_assignment",
                entity_id=teacher.id,
                action="CLASS_ASSIGNED",
                metadata={"teacher_id": str(teacher.id), "batch_id": str(bid)},
            )
        for bid in sorted(old_batch_ids - new_batch_ids, key=str):
            add_audit_log(
                db,
                actor=actor,
                entity_type="teacher_class_assignment",
                entity_id=teacher.id,
                action="CLASS_UNASSIGNED",
                metadata={"teacher_id": str(teacher.id), "batch_id": str(bid)},
            )

    return TeacherClassesReplaceResponse(
        user_id=teacher.id,
        items=[
            TeacherClassReplacedItem(
                id=r.id,
                batch_id=r.batch_id,
                batch_name=batch_map[r.batch_id].batch_name,
                batch_academic_year=getattr(batch_map[r.batch_id], "academic_year", None),
                is_primary=r.is_primary,
            )
            for r in created_rows
        ],
    )


async def get_teacher_fee_head_permissions(
    db: AsyncSession, *, user_id: UUID, actor: User
) -> TeacherFeeHeadPermsResponse:
    """List permitted fee heads for a teacher user (API-064)."""
    if actor.role == "teacher" and actor.id != user_id:
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Teachers may only view their own fee head permissions.",
            error_code="FORBIDDEN",
        )
    assert actor.institute_id is not None
    teacher = await _get_teacher_user(db, user_id=user_id, institute_id=actor.institute_id)

    rows = (
        await db.execute(
            select(TeacherFeeHeadPermission, FeeHead)
            .join(FeeHead, TeacherFeeHeadPermission.fee_head_id == FeeHead.id)
            .where(
                TeacherFeeHeadPermission.institute_id == actor.institute_id,
                TeacherFeeHeadPermission.user_id == teacher.id,
            )
            .order_by(FeeHead.is_system_default.desc(), FeeHead.head_name.asc())
        )
    ).all()

    return TeacherFeeHeadPermsResponse(
        user_id=teacher.id,
        can_collect_fees=getattr(teacher, "can_collect_fees", False),
        items=[
            TeacherFeeHeadPermItem(
                id=perm.id,
                fee_head_id=fh.id,
                head_name=fh.head_name,
                is_monthly=fh.is_monthly,
                is_active=fh.is_active,
            )
            for perm, fh in rows
        ],
    )


async def replace_teacher_fee_head_permissions(
    db: AsyncSession,
    *,
    user_id: UUID,
    payload: TeacherFeeHeadPermsReplaceRequest,
    actor: User,
) -> TeacherFeeHeadPermsReplaceResponse:
    """Atomically replace a teacher's permitted fee heads (API-065)."""
    unique_head_ids = list(dict.fromkeys(payload.fee_head_ids))
    now = now_ist()

    async with db.begin():
        assert actor.institute_id is not None
        teacher = await _get_teacher_user(db, user_id=user_id, institute_id=actor.institute_id)
        if unique_head_ids:
            found_heads = (
                await db.execute(
                    select(FeeHead.id).where(
                        FeeHead.institute_id == actor.institute_id,
                        FeeHead.id.in_(unique_head_ids),
                    )
                )
            ).scalars().all()
            if len(set(found_heads)) != len(unique_head_ids):
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Fee head not found.",
                    error_code="FEE_HEAD_NOT_FOUND",
                )

        await db.execute(
            delete(TeacherFeeHeadPermission).where(
                TeacherFeeHeadPermission.institute_id == actor.institute_id,
                TeacherFeeHeadPermission.user_id == teacher.id,
            )
        )
        for fh_id in unique_head_ids:
            db.add(
                TeacherFeeHeadPermission(
                    institute_id=actor.institute_id,
                    user_id=teacher.id,
                    fee_head_id=fh_id,
                    created_by=actor.id,
                    updated_by=actor.id,
                    created_at=now,
                    updated_at=now,
                )
            )
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="teacher_fee_head_permission",
            entity_id=teacher.id,
            action="FEE_HEAD_PERMISSION_UPDATED",
            metadata={
                "teacher_id": str(teacher.id),
                "fee_head_ids": [str(x) for x in unique_head_ids],
            },
        )

    return TeacherFeeHeadPermsReplaceResponse(user_id=teacher.id, fee_head_ids=unique_head_ids)


async def get_handover_summary(
    db: AsyncSession,
    *,
    actor: User,
    target_date: date | None = None,
    teacher_id: UUID | None = None,
) -> HandoverSummaryResponse:
    """End-of-Day Handover Summary computed on fee_receipts.created_at in IST (API-066)."""
    if actor.role == "teacher" and not getattr(actor, "can_collect_fees", False):
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view fee handover summaries.",
            error_code="FORBIDDEN",
        )

    resolved_date = target_date or today_ist()
    start_utc, end_utc = ist_day_bounds_to_utc(resolved_date)

    resolved_teacher_id = actor.id if actor.role == "teacher" else teacher_id
    conditions = [
        FeeReceipt.institute_id == actor.institute_id,
        FeeReceipt.status != "Voided",
        FeeReceipt.created_at >= start_utc,
        FeeReceipt.created_at < end_utc,
    ]
    if resolved_teacher_id is not None:
        conditions.append(FeeReceipt.created_by == resolved_teacher_id)

    rows = (
        await db.execute(select(FeeReceipt.payment_mode, FeeReceipt.amount_paid).where(*conditions))
    ).all()

    cash = Decimal("0.00")
    upi = Decimal("0.00")
    bank_transfer = Decimal("0.00")
    for mode, amt in rows:
        if mode == "Cash":
            cash += amt
        elif mode == "UPI":
            upi += amt
        elif mode == "Bank Transfer":
            bank_transfer += amt

    total = _q(cash + upi + bank_transfer)
    return HandoverSummaryResponse(
        date=resolved_date,
        teacher_id=resolved_teacher_id,
        total_collected=total,
        receipt_count=len(rows),
        by_payment_mode=HandoverByPaymentMode(
            cash=_q(cash),
            upi=_q(upi),
            bank_transfer=_q(bank_transfer),
        ),
    )


async def get_teacher_dashboard(
    db: AsyncSession, *, actor: User
) -> TeacherDashboardResponse:
    """Dedicated TeacherDashboardResponse scoped to teacher_class_assignments (API-067)."""
    today = today_ist()
    institute = (
        await db.execute(select(Institute).where(Institute.id == actor.institute_id))
    ).scalar_one()

    assigned_rows = (
        await db.execute(
            select(TeacherClassAssignment, Batch.batch_name, Batch.academic_year)
            .join(Batch, TeacherClassAssignment.batch_id == Batch.id)
            .where(
                TeacherClassAssignment.institute_id == actor.institute_id,
                TeacherClassAssignment.user_id == actor.id,
            )
            .order_by(TeacherClassAssignment.is_primary.desc(), Batch.batch_name.asc())
        )
    ).all()

    batch_ids = [row[0].batch_id for row in assigned_rows]
    active_counts: dict[UUID, int] = defaultdict(int)
    att_counts: dict[tuple[UUID, str], int] = defaultdict(int)

    if batch_ids:
        stu_counts = (
            await db.execute(
                select(Student.batch_id, func.count(Student.id))
                .where(
                    Student.institute_id == actor.institute_id,
                    Student.batch_id.in_(batch_ids),
                    Student.status == "Active",
                )
                .group_by(Student.batch_id)
            )
        ).all()
        for bid, cnt in stu_counts:
            active_counts[bid] = int(cnt)

        att_rows = (
            await db.execute(
                select(Attendance.batch_id, Attendance.status, func.count(Attendance.id))
                .where(
                    Attendance.institute_id == actor.institute_id,
                    Attendance.batch_id.in_(batch_ids),
                    Attendance.attendance_date == today,
                )
                .group_by(Attendance.batch_id, Attendance.status)
            )
        ).all()
        for bid, st, cnt in att_rows:
            att_counts[(bid, st)] = int(cnt)

    assigned_classes = []
    for row in assigned_rows:
        tca, batch_name = row[0], row[1]
        batch_ay = row[2] if len(row) > 2 else None
        p_cnt = att_counts.get((tca.batch_id, "Present"), 0)
        l_cnt = att_counts.get((tca.batch_id, "Late"), 0)
        a_cnt = att_counts.get((tca.batch_id, "Absent"), 0)
        assigned_classes.append(
            TeacherAssignedClassItem(
                batch_id=tca.batch_id,
                batch_name=batch_name,
                batch_academic_year=batch_ay,
                is_primary=tca.is_primary,
                active_student_count=active_counts.get(tca.batch_id, 0),
                today_present_count=p_cnt,
                today_late_count=l_cnt,
                today_absent_count=a_cnt,
                today_marked_count=p_cnt + l_cnt + a_cnt,
            )
        )

    can_collect = getattr(actor, "can_collect_fees", False)
    handover: HandoverSummaryResponse | None = None
    if can_collect:
        handover = await get_handover_summary(db, actor=actor, target_date=today)

    return TeacherDashboardResponse(
        institute_type=cast(InstituteType, getattr(institute, "institute_type", "tuition")),
        can_collect_fees=can_collect,
        today_date=today,
        assigned_classes=assigned_classes,
        handover_summary=handover,
    )


async def get_teacher_students(
    db: AsyncSession,
    *,
    actor: User,
    batch_id: UUID | None = None,
    search: str | None = None,
) -> TeacherStudentListResponse:
    """Dedicated TeacherStudentResponse list scoped to teacher_class_assignments (API-068)."""
    assigned_batch_ids = (
        await db.execute(
            select(TeacherClassAssignment.batch_id).where(
                TeacherClassAssignment.institute_id == actor.institute_id,
                TeacherClassAssignment.user_id == actor.id,
            )
        )
    ).scalars().all()
    assigned_set = set(assigned_batch_ids)

    if batch_id is not None:
        if batch_id not in assigned_set:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Batch not found or not assigned to teacher.",
                error_code="BATCH_NOT_FOUND",
            )
        target_batches = [batch_id]
    else:
        target_batches = list(assigned_set)

    if not target_batches:
        return TeacherStudentListResponse(items=[], total=0)

    conditions = [
        Student.institute_id == actor.institute_id,
        Student.batch_id.in_(target_batches),
    ]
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

    rows = (
        await db.execute(
            select(Student, Batch.batch_name, Batch.academic_year)
            .join(Batch, Student.batch_id == Batch.id)
            .where(*conditions)
            .order_by(Student.student_code.asc(), Student.full_name.asc())
        )
    ).all()

    can_collect = getattr(actor, "can_collect_fees", False)
    balances_by_student: dict[UUID, list[TeacherPermittedFeeBalance]] = defaultdict(list)

    if can_collect and rows:
        today = today_ist()
        current_month = f"{today.year:04d}-{today.month:02d}"
        month_first = month_first_day(current_month)
        student_ids = [row[0].id for row in rows]

        perm_heads = (
            await db.execute(
                select(FeeHead)
                .join(
                    TeacherFeeHeadPermission,
                    TeacherFeeHeadPermission.fee_head_id == FeeHead.id,
                )
                .where(
                    TeacherFeeHeadPermission.institute_id == actor.institute_id,
                    TeacherFeeHeadPermission.user_id == actor.id,
                    FeeHead.is_active.is_(True),
                )
                .order_by(FeeHead.is_system_default.desc(), FeeHead.head_name.asc())
            )
        ).scalars().all()

        if perm_heads:
            head_ids = [fh.id for fh in perm_heads]
            rcpts = (
                await db.execute(
                    select(FeeReceipt).where(
                        FeeReceipt.institute_id == actor.institute_id,
                        FeeReceipt.student_id.in_(student_ids),
                        FeeReceipt.fee_head_id.in_(head_ids),
                        FeeReceipt.fee_month == current_month,
                        FeeReceipt.status != "Voided",
                    )
                )
            ).scalars().all()
            rcpt_map: dict[tuple[UUID, UUID], list[FeeReceipt]] = defaultdict(list)
            for r in rcpts:
                rcpt_map[(r.student_id, r.fee_head_id)].append(r)

            ov_rows = (
                await db.execute(
                    select(StudentFeeOverride)
                    .where(
                        StudentFeeOverride.institute_id == actor.institute_id,
                        StudentFeeOverride.student_id.in_(student_ids),
                        StudentFeeOverride.fee_head_id.in_(head_ids),
                        StudentFeeOverride.effective_from <= month_first,
                    )
                    .order_by(StudentFeeOverride.effective_from.desc())
                )
            ).scalars().all()
            latest_ov: dict[tuple[UUID, UUID], StudentFeeOverride] = {}
            for ov in ov_rows:
                latest_ov.setdefault((ov.student_id, ov.fee_head_id), ov)

            for row in rows:
                stu = row[0]
                for fh in perm_heads:
                    stu_rcpts = rcpt_map.get((stu.id, fh.id), [])
                    paid = _q(sum((r.amount_paid for r in stu_rcpts), Decimal("0.00")))
                    disc = _q(
                        sum(
                            (
                                getattr(r, "discount_amount", Decimal("0.00")) or Decimal("0.00")
                                for r in stu_rcpts
                            ),
                            Decimal("0.00"),
                        )
                    )
                    if not fh.is_monthly:
                        due = paid
                        bal = Decimal("0.00")
                    elif fh.is_system_default:
                        due = _q(stu_rcpts[0].amount_due if stu_rcpts else stu.monthly_fee_amount)
                        bal = _q(max(Decimal("0.00"), due - (paid + disc)))
                    else:
                        ov = latest_ov.get((stu.id, fh.id))
                        if ov is None or not ov.is_enrolled:
                            if not stu_rcpts:
                                continue
                            due = _q(stu_rcpts[0].amount_due)
                        else:
                            due = _q(stu_rcpts[0].amount_due if stu_rcpts else ov.amount)
                        bal = _q(max(Decimal("0.00"), due - (paid + disc)))

                    balances_by_student[stu.id].append(
                        TeacherPermittedFeeBalance(
                            fee_head_id=fh.id,
                            head_name=fh.head_name,
                            is_monthly=fh.is_monthly,
                            amount_due=due,
                            total_paid=paid,
                            balance_remaining=bal,
                        )
                    )

    items = [
        TeacherStudentItem(
            id=row[0].id,
            student_code=row[0].student_code,
            full_name=row[0].full_name,
            parent_name=row[0].parent_name,
            parent_whatsapp=row[0].parent_whatsapp,
            batch_id=row[0].batch_id,
            batch_name=row[1],
            batch_academic_year=row[2] if len(row) > 2 else None,
            status=cast(StudentStatusType, row[0].status),
            permitted_fee_balances=balances_by_student.get(row[0].id, []) if can_collect else None,
        )
        for row in rows
    ]
    return TeacherStudentListResponse(items=items, total=len(items))
