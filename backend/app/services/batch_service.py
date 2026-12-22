"""Batch / Class master service (REQ-003, REQ-015)."""

from decimal import Decimal
from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import normalize_name, normalize_whitespace, now_ist
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.rollover import StudentPromotion
from app.models.student import Student
from app.models.teacher_assignment import TeacherClassAssignment
from app.models.user import User
from app.schemas.batch import (
    BatchCreateRequest,
    BatchCreateResponse,
    BatchListItem,
    BatchListResponse,
    BatchUpdateRequest,
    BatchUpdateResponse,
    TeacherBatchItem,
    TeacherBatchListResponse,
)
from app.services.audit_service import add_audit_log


async def list_batches(
    db: AsyncSession,
    *,
    institute_id: UUID,
    is_active: bool | None,
    academic_year: str | None = None,
    teacher_id: UUID | None = None,
) -> BatchListResponse | TeacherBatchListResponse:
    """List batches scoped to current_user.institute_id with active student count (API-008)."""
    active_count_subq = (
        select(Student.batch_id, func.count(Student.id).label("active_count"))
        .where(Student.institute_id == institute_id, Student.status == "Active")
        .group_by(Student.batch_id)
        .subquery()
    )

    stmt = (
        select(
            Batch,
            func.coalesce(active_count_subq.c.active_count, 0).label("active_student_count"),
        )
        .outerjoin(active_count_subq, Batch.id == active_count_subq.c.batch_id)
        .where(Batch.institute_id == institute_id)
        .order_by(Batch.is_active.desc(), Batch.batch_name.asc())
    )
    if teacher_id is not None:
        assigned_subq = (
            select(TeacherClassAssignment.batch_id)
            .where(
                TeacherClassAssignment.institute_id == institute_id,
                TeacherClassAssignment.user_id == teacher_id,
            )
            .subquery()
        )
        stmt = stmt.where(Batch.id.in_(select(assigned_subq.c.batch_id)))
    if is_active is not None:
        stmt = stmt.where(Batch.is_active == is_active)
    if academic_year is not None:
        stmt = stmt.where(Batch.academic_year == academic_year)

    rows = (await db.execute(stmt)).all()
    if teacher_id is not None:
        t_items = [
            TeacherBatchItem(
                id=batch.id,
                batch_name=batch.batch_name,
                schedule_description=batch.schedule_description,
                academic_year=getattr(batch, "academic_year", None),
                batch_academic_year=getattr(batch, "academic_year", None),
                is_active=batch.is_active,
                active_student_count=int(active_count),
                created_at=batch.created_at,
                updated_at=batch.updated_at,
            )
            for batch, active_count in rows
        ]
        return TeacherBatchListResponse(items=t_items, total=len(t_items))

    items = [
        BatchListItem(
            id=batch.id,
            batch_name=batch.batch_name,
            schedule_description=batch.schedule_description,
            academic_year=getattr(batch, "academic_year", None),
            batch_academic_year=getattr(batch, "academic_year", None),
            default_monthly_fee=batch.default_monthly_fee,
            is_active=batch.is_active,
            active_student_count=int(active_count),
            created_at=batch.created_at,
            updated_at=batch.updated_at,
        )
        for batch, active_count in rows
    ]
    return BatchListResponse(items=items, total=len(items))


async def create_batch(
    db: AsyncSession, payload: BatchCreateRequest, actor: User
) -> BatchCreateResponse:
    """Create a new tuition batch with duplicate-name protection (API-009)."""
    cleaned_name = normalize_whitespace(payload.batch_name)
    norm_name = normalize_name(cleaned_name)
    cleaned_sched = (
        normalize_whitespace(payload.schedule_description)
        if payload.schedule_description is not None and payload.schedule_description.strip()
        else None
    )

    try:
        async with db.begin():
            inst_type = (
                await db.execute(
                    select(Institute.institute_type).where(Institute.id == actor.institute_id)
                )
            ).scalar_one_or_none()
            if inst_type == "school" and payload.academic_year is None:
                raise AppException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="academic_year is required in school mode.",
                    error_code="VALIDATION_ERROR",
                )
            if payload.default_monthly_fee <= Decimal("0.00") and inst_type != "school":
                raise AppException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Monthly fee must be greater than 0 in tuition mode",
                    error_code="VALIDATION_ERROR",
                )

            year_cond = (
                Batch.academic_year.is_(None)
                if payload.academic_year is None
                else Batch.academic_year == payload.academic_year
            )
            existing = (
                await db.execute(
                    select(Batch.id).where(
                        Batch.institute_id == actor.institute_id,
                        func.lower(func.regexp_replace(func.btrim(Batch.batch_name), r"\s+", " ", "g"))
                        == norm_name,
                        year_cond,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A batch with this name already exists.",
                    error_code="DUPLICATE_BATCH_NAME",
                )

            now = now_ist()
            batch = Batch(
                institute_id=actor.institute_id,
                batch_name=cleaned_name,
                schedule_description=cleaned_sched,
                default_monthly_fee=payload.default_monthly_fee,
                academic_year=payload.academic_year,
                is_active=True,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(batch)
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="batch",
                entity_id=batch.id,
                action="CREATE",
                metadata={
                    "batch_name": batch.batch_name,
                    "default_monthly_fee": str(batch.default_monthly_fee),
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A batch with this name already exists.",
            error_code="DUPLICATE_BATCH_NAME",
        ) from exc

    return BatchCreateResponse.model_validate(batch)


async def update_batch(
    db: AsyncSession, batch_id: UUID, payload: BatchUpdateRequest, actor: User
) -> BatchUpdateResponse:
    """Update or archive a batch atomically (API-010)."""
    try:
        async with db.begin():
            batch = (
                await db.execute(
                    select(Batch)
                    .where(Batch.id == batch_id, Batch.institute_id == actor.institute_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if batch is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Batch not found.",
                    error_code="BATCH_NOT_FOUND",
                )

            if payload.is_active is False and batch.is_active is True:
                active_students = (
                    await db.execute(
                        select(func.count(Student.id)).where(
                            Student.batch_id == batch_id,
                            Student.institute_id == actor.institute_id,
                            Student.status == "Active",
                        )
                    )
                ).scalar_one()
                if active_students > 0:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Cannot deactivate a batch that currently has Active students assigned.",
                        error_code="BATCH_HAS_ACTIVE_STUDENTS",
                    )

            action = "UPDATE"
            changed_fields: list[str] = []
            target_academic_year = batch.academic_year

            if "academic_year" in payload.model_fields_set:
                if payload.academic_year is None:
                    inst_type = (
                        await db.execute(
                            select(Institute.institute_type).where(Institute.id == actor.institute_id)
                        )
                    ).scalar_one_or_none()
                    if inst_type == "school":
                        raise AppException(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="academic_year is required in school mode.",
                            error_code="VALIDATION_ERROR",
                        )
                if payload.academic_year != batch.academic_year:
                    has_history = any(
                        [
                            (
                                await db.execute(
                                    select(Student.id).where(Student.batch_id == batch_id).limit(1)
                                )
                            ).scalar_one_or_none()
                            is not None,
                            (
                                await db.execute(
                                    select(FeeReceipt.id)
                                    .where(FeeReceipt.batch_id == batch_id)
                                    .limit(1)
                                )
                            ).scalar_one_or_none()
                            is not None,
                            (
                                await db.execute(
                                    select(Attendance.id)
                                    .where(Attendance.batch_id == batch_id)
                                    .limit(1)
                                )
                            ).scalar_one_or_none()
                            is not None,
                            (
                                await db.execute(
                                    select(Exam.id).where(Exam.batch_id == batch_id).limit(1)
                                )
                            ).scalar_one_or_none()
                            is not None,
                            (
                                await db.execute(
                                    select(StudentPromotion.id)
                                    .where(
                                        or_(
                                            StudentPromotion.from_batch_id == batch_id,
                                            StudentPromotion.to_batch_id == batch_id,
                                        )
                                    )
                                    .limit(1)
                                )
                            ).scalar_one_or_none()
                            is not None,
                        ]
                    )
                    if has_history:
                        raise AppException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail="Cannot change academic_year for a batch with historical records.",
                            error_code="ACADEMIC_YEAR_LOCKED",
                        )
                    batch.academic_year = payload.academic_year
                    target_academic_year = payload.academic_year
                    changed_fields.append("academic_year")

            if payload.batch_name is not None:
                cleaned_name = normalize_whitespace(payload.batch_name)
                norm_name = normalize_name(cleaned_name)
                year_cond = (
                    Batch.academic_year.is_(None)
                    if target_academic_year is None
                    else Batch.academic_year == target_academic_year
                )
                conflict = (
                    await db.execute(
                        select(Batch.id).where(
                            Batch.institute_id == actor.institute_id,
                            Batch.id != batch_id,
                            func.lower(
                                func.regexp_replace(func.btrim(Batch.batch_name), r"\s+", " ", "g")
                            )
                            == norm_name,
                            year_cond,
                        )
                    )
                ).scalar_one_or_none()
                if conflict is not None:
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="A batch with this name already exists.",
                        error_code="DUPLICATE_BATCH_NAME",
                    )
                batch.batch_name = cleaned_name
                changed_fields.append("batch_name")

            if payload.schedule_description is not None:
                batch.schedule_description = (
                    normalize_whitespace(payload.schedule_description)
                    if payload.schedule_description.strip()
                    else None
                )
                changed_fields.append("schedule_description")

            if payload.default_monthly_fee is not None:
                if payload.default_monthly_fee <= Decimal("0.00"):
                    inst_type = (
                        await db.execute(
                            select(Institute.institute_type).where(Institute.id == actor.institute_id)
                        )
                    ).scalar_one_or_none()
                    if inst_type != "school":
                        raise AppException(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="Monthly fee must be greater than 0 in tuition mode",
                            error_code="VALIDATION_ERROR",
                        )
                batch.default_monthly_fee = payload.default_monthly_fee
                changed_fields.append("default_monthly_fee")

            if payload.is_active is not None and payload.is_active != batch.is_active:
                action = "DEACTIVATE" if payload.is_active is False else "REACTIVATE"
                batch.is_active = payload.is_active
                changed_fields.append("is_active")

            batch.updated_by = actor.id
            batch.updated_at = now_ist()
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="batch",
                entity_id=batch.id,
                action=action,
                metadata={"changed_fields": changed_fields, "is_active": batch.is_active},
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A batch with this name already exists.",
            error_code="DUPLICATE_BATCH_NAME",
        ) from exc

    return BatchUpdateResponse.model_validate(batch)
