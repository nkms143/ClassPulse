"""Student directory, enrollment, and deactivation service (REQ-004, REQ-005, REQ-015)."""

from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import escape_ilike, normalize_name, normalize_whitespace, now_ist, today_ist
from app.models.batch import Batch
from app.models.student import Student
from app.models.user import User
from app.schemas.student import (
    StudentCreateRequest,
    StudentCreateResponse,
    StudentDetailResponse,
    StudentListItem,
    StudentListResponse,
    StudentUpdateRequest,
    StudentUpdateResponse,
)
from app.services.audit_service import add_audit_log


async def list_students(
    db: AsyncSession,
    *,
    institute_id: UUID,
    batch_id: UUID | None,
    status_filter: str | None,
    search: str | None,
    page: int,
    page_size: int,
) -> StudentListResponse:
    """Search and filter students scoped to current_user.institute_id (API-011)."""
    conditions = [Student.institute_id == institute_id]
    if batch_id is not None:
        conditions.append(Student.batch_id == batch_id)
    if status_filter is not None:
        conditions.append(Student.status == status_filter)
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

    total = (await db.execute(select(func.count(Student.id)).where(*conditions))).scalar_one()

    stmt = (
        select(Student, Batch.batch_name)
        .join(Batch, Student.batch_id == Batch.id)
        .where(*conditions)
        .order_by(Student.created_at.desc(), Student.full_name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()

    items = [
        StudentListItem(
            id=student.id,
            student_code=student.student_code,
            full_name=student.full_name,
            parent_name=student.parent_name,
            parent_whatsapp=student.parent_whatsapp,
            batch_id=student.batch_id,
            batch_name=batch_name,
            monthly_fee_amount=student.monthly_fee_amount,
            billing_cycle_day=student.billing_cycle_day,
            enrollment_date=student.enrollment_date,
            status=student.status,
            created_at=student.created_at,
            updated_at=student.updated_at,
        )
        for student, batch_name in rows
    ]
    return StudentListResponse(items=items, total=total, page=page, page_size=page_size)


async def get_student_detail(
    db: AsyncSession, student_id: UUID, *, institute_id: UUID
) -> StudentDetailResponse:
    """Fetch single student detail with batch name scoped to institute_id (API-012)."""
    row = (
        await db.execute(
            select(Student, Batch.batch_name)
            .join(Batch, Student.batch_id == Batch.id)
            .where(Student.id == student_id, Student.institute_id == institute_id)
        )
    ).one_or_none()
    if row is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found.",
            error_code="STUDENT_NOT_FOUND",
        )
    student, batch_name = row
    return StudentDetailResponse(
        id=student.id,
        student_code=student.student_code,
        full_name=student.full_name,
        parent_name=student.parent_name,
        parent_whatsapp=student.parent_whatsapp,
        batch_id=student.batch_id,
        batch_name=batch_name,
        monthly_fee_amount=student.monthly_fee_amount,
        billing_cycle_day=student.billing_cycle_day,
        enrollment_date=student.enrollment_date,
        status=student.status,
        created_by=student.created_by,
        updated_by=student.updated_by,
        created_at=student.created_at,
        updated_at=student.updated_at,
    )


async def create_student(
    db: AsyncSession, payload: StudentCreateRequest, actor: User
) -> StudentCreateResponse:
    """Create a student profile with auto-generated Student ID and duplicate prevention (API-013)."""
    cleaned_name = normalize_whitespace(payload.full_name)
    norm_name = normalize_name(cleaned_name)
    cleaned_parent = normalize_whitespace(payload.parent_name)

    try:
        async with db.begin():
            batch = (
                await db.execute(
                    select(Batch)
                    .where(Batch.id == payload.batch_id, Batch.institute_id == actor.institute_id)
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if batch is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Batch not found.",
                    error_code="BATCH_NOT_FOUND",
                )
            if not batch.is_active:
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Referenced batch is inactive.",
                    error_code="INACTIVE_BATCH",
                )

            existing = (
                await db.execute(
                    select(Student.id).where(
                        Student.institute_id == actor.institute_id,
                        Student.normalized_full_name == norm_name,
                        Student.parent_whatsapp == payload.parent_whatsapp,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Duplicate student with same full_name and parent_whatsapp.",
                    error_code="DUPLICATE_STUDENT",
                )

            seq_val = (await db.execute(text("SELECT nextval('student_code_seq')"))).scalar_one()
            student_code = f"CP-{today_ist().year}-{int(seq_val):04d}"

            fee_amount = (
                payload.monthly_fee_amount
                if payload.monthly_fee_amount is not None
                else batch.default_monthly_fee
            )
            now = now_ist()
            student = Student(
                institute_id=actor.institute_id,
                student_code=student_code,
                full_name=cleaned_name,
                normalized_full_name=norm_name,
                parent_name=cleaned_parent,
                parent_whatsapp=payload.parent_whatsapp,
                batch_id=batch.id,
                monthly_fee_amount=fee_amount,
                billing_cycle_day=payload.billing_cycle_day,
                enrollment_date=payload.enrollment_date,
                status=payload.status,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(student)
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="student",
                entity_id=student.id,
                action="CREATE",
                metadata={
                    "student_code": student.student_code,
                    "batch_id": str(student.batch_id),
                    "monthly_fee_amount": str(student.monthly_fee_amount),
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate student with same full_name and parent_whatsapp.",
            error_code="DUPLICATE_STUDENT",
        ) from exc

    return StudentCreateResponse(
        id=student.id,
        student_code=student.student_code,
        full_name=student.full_name,
        parent_name=student.parent_name,
        parent_whatsapp=student.parent_whatsapp,
        batch_id=student.batch_id,
        batch_name=batch.batch_name,
        monthly_fee_amount=student.monthly_fee_amount,
        billing_cycle_day=student.billing_cycle_day,
        enrollment_date=student.enrollment_date,
        status=student.status,
        created_by=student.created_by,
        updated_by=student.updated_by,
        created_at=student.created_at,
        updated_at=student.updated_at,
    )


async def update_student(
    db: AsyncSession, student_id: UUID, payload: StudentUpdateRequest, actor: User
) -> StudentUpdateResponse:
    """Update or deactivate/reactivate a student atomically (API-014)."""
    try:
        async with db.begin():
            student = (
                await db.execute(
                    select(Student).where(
                        Student.id == student_id, Student.institute_id == actor.institute_id
                    )
                )
            ).scalar_one_or_none()
            if student is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student not found.",
                    error_code="STUDENT_NOT_FOUND",
                )

            target_batch_id = payload.batch_id or student.batch_id
            batch = (
                await db.execute(
                    select(Batch)
                    .where(Batch.id == target_batch_id, Batch.institute_id == actor.institute_id)
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if batch is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Target batch not found.",
                    error_code="BATCH_NOT_FOUND",
                )
            if payload.batch_id is not None and not batch.is_active:
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Target batch is inactive.",
                    error_code="INACTIVE_BATCH",
                )

            changed_fields: list[str] = []
            action = "UPDATE"

            if payload.full_name is not None:
                student.full_name = normalize_whitespace(payload.full_name)
                student.normalized_full_name = normalize_name(student.full_name)
                changed_fields.append("full_name")

            if payload.parent_name is not None:
                student.parent_name = normalize_whitespace(payload.parent_name)
                changed_fields.append("parent_name")

            if payload.parent_whatsapp is not None:
                student.parent_whatsapp = payload.parent_whatsapp
                changed_fields.append("parent_whatsapp")

            if payload.batch_id is not None and payload.batch_id != student.batch_id:
                student.batch_id = payload.batch_id
                changed_fields.append("batch_id")

            if payload.monthly_fee_amount is not None:
                student.monthly_fee_amount = payload.monthly_fee_amount
                changed_fields.append("monthly_fee_amount")

            if payload.billing_cycle_day is not None:
                student.billing_cycle_day = payload.billing_cycle_day
                changed_fields.append("billing_cycle_day")

            if payload.enrollment_date is not None:
                student.enrollment_date = payload.enrollment_date
                changed_fields.append("enrollment_date")

            if payload.status is not None and payload.status != student.status:
                action = "DEACTIVATE" if payload.status == "Inactive" else "REACTIVATE"
                student.status = payload.status
                changed_fields.append("status")

            conflict = (
                await db.execute(
                    select(Student.id).where(
                        Student.institute_id == actor.institute_id,
                        Student.id != student_id,
                        Student.normalized_full_name == student.normalized_full_name,
                        Student.parent_whatsapp == student.parent_whatsapp,
                    )
                )
            ).scalar_one_or_none()
            if conflict is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Duplicate student with same full_name and parent_whatsapp.",
                    error_code="DUPLICATE_STUDENT",
                )

            student.updated_by = actor.id
            student.updated_at = now_ist()
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="student",
                entity_id=student.id,
                action=action,
                metadata={"changed_fields": changed_fields, "status": student.status},
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate student with same full_name and parent_whatsapp.",
            error_code="DUPLICATE_STUDENT",
        ) from exc

    return StudentUpdateResponse(
        id=student.id,
        student_code=student.student_code,
        full_name=student.full_name,
        parent_name=student.parent_name,
        parent_whatsapp=student.parent_whatsapp,
        batch_id=student.batch_id,
        batch_name=batch.batch_name,
        monthly_fee_amount=student.monthly_fee_amount,
        billing_cycle_day=student.billing_cycle_day,
        enrollment_date=student.enrollment_date,
        status=student.status,
        updated_by=student.updated_by,
        updated_at=student.updated_at,
    )
