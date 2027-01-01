"""Student directory, enrollment, and deactivation service (REQ-004, REQ-005, REQ-015)."""

import calendar
import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, TypedDict, cast
from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import escape_ilike, normalize_name, normalize_whitespace, now_ist, today_ist
from app.models.batch import Batch
from app.models.institute import Institute
from app.models.message_log import MessageLog
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.user import User
from app.schemas.student import (
    BulkWhatsAppConsentRequest,
    BulkWhatsAppConsentResponse,
    MessageLogSentRequest,
    MessageLogSentResponse,
    MessageRecipientItem,
    MessageRecipientsResponse,
    StudentBirthdayItem,
    StudentBirthdaysResponse,
    StudentCreateRequest,
    StudentCreateResponse,
    StudentDetailResponse,
    StudentListItem,
    StudentListResponse,
    StudentStatusType,
    StudentUpdateRequest,
    StudentUpdateResponse,
    WhatsAppOptInSourceType,
    WhatsAppOptOutReasonType,
)
from app.services.audit_service import add_audit_log

logger = logging.getLogger("classpulse")


class _ConsentFields(TypedDict):
    whatsapp_opt_in: bool
    whatsapp_opt_in_at: Any
    whatsapp_opt_in_by: UUID | None
    whatsapp_opt_in_source: WhatsAppOptInSourceType | None
    whatsapp_opt_in_note: str | None
    whatsapp_opt_out_at: Any
    whatsapp_opt_out_reason: WhatsAppOptOutReasonType | None


def _consent_fields(student: Student) -> _ConsentFields:
    return {
        "whatsapp_opt_in": getattr(student, "whatsapp_opt_in", False) is True,
        "whatsapp_opt_in_at": getattr(student, "whatsapp_opt_in_at", None),
        "whatsapp_opt_in_by": getattr(student, "whatsapp_opt_in_by", None),
        "whatsapp_opt_in_source": cast(
            WhatsAppOptInSourceType | None, getattr(student, "whatsapp_opt_in_source", None)
        ),
        "whatsapp_opt_in_note": getattr(student, "whatsapp_opt_in_note", None),
        "whatsapp_opt_out_at": getattr(student, "whatsapp_opt_out_at", None),
        "whatsapp_opt_out_reason": cast(
            WhatsAppOptOutReasonType | None, getattr(student, "whatsapp_opt_out_reason", None)
        ),
    }


def _validate_opt_in_source_and_note(
    source: str | None,
    note: str | None,
) -> tuple[str, str | None]:
    if not source:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="whatsapp_opt_in_source is required when enabling WhatsApp opt-in.",
            error_code="VALIDATION_ERROR",
        )
    cleaned_note = note.strip() if isinstance(note, str) else None
    if cleaned_note == "":
        cleaned_note = None
    if source == "verbal_office" and not cleaned_note:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="whatsapp_opt_in_note is required for verbal_office consent.",
            error_code="VALIDATION_ERROR",
        )
    if cleaned_note is not None and len(cleaned_note) > 200:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="whatsapp_opt_in_note must be 200 characters or fewer.",
            error_code="VALIDATION_ERROR",
        )
    return source, cleaned_note


def _handle_student_integrity_error(exc: IntegrityError) -> AppException:
    """Map PostgreSQL IntegrityError accurately without masking non-duplicate failures."""
    orig = getattr(exc, "orig", None)
    constraint_name = getattr(orig, "constraint_name", None) or getattr(
        getattr(orig, "diag", None), "constraint_name", None
    )
    err_text = f"{constraint_name or ''} {orig or exc}".lower()

    if (
        "uq_students_institute_name_whatsapp" in err_text
        or "uq_students_normalized_name_whatsapp" in err_text
    ):
        return AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate student with same full_name and parent_whatsapp.",
            error_code="DUPLICATE_STUDENT",
        )
    if "uq_students_student_code" in err_text:
        return AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Student code conflict occurred; please retry.",
            error_code="DUPLICATE_STUDENT_CODE",
        )

    logger.error(
        "Student IntegrityError (constraint=%s): %s",
        constraint_name,
        orig or exc,
    )
    if "check" in err_text or "ck_" in err_text or "monthly_fee_amount" in err_text:
        return AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Student data violates database validation constraints.",
            error_code="CONSTRAINT_VIOLATION",
        )
    return AppException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unable to save student due to a database integrity constraint.",
        error_code="INTEGRITY_ERROR",
    )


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
        select(Student, Batch.batch_name, Batch.academic_year)
        .join(Batch, Student.batch_id == Batch.id)
        .where(*conditions)
        .order_by(Student.created_at.desc(), Student.full_name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()

    items = [
        StudentListItem(
            id=row[0].id,
            student_code=row[0].student_code,
            full_name=row[0].full_name,
            parent_name=row[0].parent_name,
            parent_whatsapp=row[0].parent_whatsapp,
            batch_id=row[0].batch_id,
            batch_name=row[1],
            batch_academic_year=row[2] if len(row) > 2 else None,
            monthly_fee_amount=row[0].monthly_fee_amount,
            billing_cycle_day=row[0].billing_cycle_day,
            date_of_birth=getattr(row[0], "date_of_birth", None),
            enrollment_date=row[0].enrollment_date,
            status=row[0].status,
            **_consent_fields(row[0]),
            created_at=row[0].created_at,
            updated_at=row[0].updated_at,
        )
        for row in rows
    ]
    return StudentListResponse(items=items, total=total, page=page, page_size=page_size)


async def get_student_detail(
    db: AsyncSession, student_id: UUID, *, institute_id: UUID
) -> StudentDetailResponse:
    """Fetch single student detail with batch name scoped to institute_id (API-012)."""
    row = (
        await db.execute(
            select(Student, Batch.batch_name, Batch.academic_year)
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
    student, batch_name = row[0], row[1]
    batch_ay = row[2] if len(row) > 2 else None
    return StudentDetailResponse(
        id=student.id,
        student_code=student.student_code,
        full_name=student.full_name,
        parent_name=student.parent_name,
        parent_whatsapp=student.parent_whatsapp,
        batch_id=student.batch_id,
        batch_name=batch_name,
        batch_academic_year=batch_ay,
        monthly_fee_amount=student.monthly_fee_amount,
        billing_cycle_day=student.billing_cycle_day,
        enrollment_date=student.enrollment_date,
        status=cast(StudentStatusType, student.status),
        **_consent_fields(student),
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
            if fee_amount <= Decimal("0.00"):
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
            now = now_ist()
            opt_in_at = None
            opt_in_by = None
            opt_in_source = None
            opt_in_note = None
            if payload.whatsapp_opt_in:
                opt_in_source, opt_in_note = _validate_opt_in_source_and_note(
                    payload.whatsapp_opt_in_source, payload.whatsapp_opt_in_note
                )
                opt_in_at = now
                opt_in_by = actor.id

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
                date_of_birth=payload.date_of_birth,
                enrollment_date=payload.enrollment_date,
                status=payload.status,
                whatsapp_opt_in=payload.whatsapp_opt_in,
                whatsapp_opt_in_at=opt_in_at,
                whatsapp_opt_in_by=opt_in_by,
                whatsapp_opt_in_source=opt_in_source,
                whatsapp_opt_in_note=opt_in_note,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(student)
            await db.flush()

            db.add(
                StudentFeeHistory(
                    institute_id=actor.institute_id,
                    student_id=student.id,
                    batch_id=student.batch_id,
                    monthly_fee_amount=student.monthly_fee_amount,
                    effective_from=date(student.enrollment_date.year, student.enrollment_date.month, 1),
                    effective_to=None,
                    reason="Initial enrollment",
                    created_by=actor.id,
                    created_at=now,
                )
            )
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
        raise _handle_student_integrity_error(exc) from exc

    return StudentCreateResponse(
        id=student.id,
        student_code=student.student_code,
        full_name=student.full_name,
        parent_name=student.parent_name,
        parent_whatsapp=student.parent_whatsapp,
        batch_id=student.batch_id,
        batch_name=batch.batch_name,
        batch_academic_year=getattr(batch, "academic_year", None),
        monthly_fee_amount=student.monthly_fee_amount,
        billing_cycle_day=student.billing_cycle_day,
        enrollment_date=student.enrollment_date,
        status=cast(StudentStatusType, student.status),
        **_consent_fields(student),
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
                    select(Student)
                    .where(Student.id == student_id, Student.institute_id == actor.institute_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if student is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student not found.",
                    error_code="STUDENT_NOT_FOUND",
                )

            old_batch_id = student.batch_id
            old_fee = student.monthly_fee_amount
            old_whatsapp = student.parent_whatsapp
            phone_changed = False
            consent_audit_meta: dict[str, Any] | None = None
            consent_audit_reason: str | None = None
            now_upd = now_ist()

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
                if payload.parent_whatsapp != old_whatsapp:
                    phone_changed = True
                    student.parent_whatsapp = payload.parent_whatsapp
                    changed_fields.append("parent_whatsapp")
                else:
                    student.parent_whatsapp = payload.parent_whatsapp

            if payload.batch_id is not None and payload.batch_id != student.batch_id:
                student.batch_id = payload.batch_id
                changed_fields.append("batch_id")

            if payload.monthly_fee_amount is not None:
                if payload.monthly_fee_amount <= Decimal("0.00"):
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
                student.monthly_fee_amount = payload.monthly_fee_amount
                changed_fields.append("monthly_fee_amount")

            if payload.billing_cycle_day is not None:
                student.billing_cycle_day = payload.billing_cycle_day
                changed_fields.append("billing_cycle_day")

            if "date_of_birth" in payload.model_fields_set:
                student.date_of_birth = payload.date_of_birth
                changed_fields.append("date_of_birth")

            if payload.enrollment_date is not None:
                student.enrollment_date = payload.enrollment_date
                changed_fields.append("enrollment_date")

            if payload.status is not None and payload.status != student.status:
                action = "DEACTIVATE" if payload.status == "Inactive" else "REACTIVATE"
                student.status = payload.status
                changed_fields.append("status")

            # --- WhatsApp consent rules (REQ-004, EDGE-062) ---
            if phone_changed and getattr(student, "whatsapp_opt_in", False) is True:
                # Reset ONLY opted-in students to NUMBER_CHANGED (even if whatsapp_opt_in=True is echoed).
                prev_snapshot = {
                    "previous_opt_in": True,
                    "previous_opt_in_source": getattr(student, "whatsapp_opt_in_source", None),
                    "previous_opt_out_reason": getattr(student, "whatsapp_opt_out_reason", None),
                    "new_opt_in": False,
                    "new_opt_out_reason": "NUMBER_CHANGED",
                }
                student.whatsapp_opt_in = False
                student.whatsapp_opt_out_at = now_upd
                student.whatsapp_opt_out_reason = "NUMBER_CHANGED"
                changed_fields.append("whatsapp_opt_in")
                consent_audit_reason = "parent_whatsapp_changed"
                consent_audit_meta = prev_snapshot
            else:
                # If phone changed while student was NOT opted in, or phone did not change:
                # process submitted consent fields by the normal rules, including PROVIDER_OPTOUT admin override.
                opt_in_submitted = "whatsapp_opt_in" in payload.model_fields_set and payload.whatsapp_opt_in is not None
                source_submitted = "whatsapp_opt_in_source" in payload.model_fields_set
                note_submitted = "whatsapp_opt_in_note" in payload.model_fields_set
                cur_opt_in = getattr(student, "whatsapp_opt_in", False) is True
                cur_source = getattr(student, "whatsapp_opt_in_source", None)
                cur_note = getattr(student, "whatsapp_opt_in_note", None)
                cur_out_reason = getattr(student, "whatsapp_opt_out_reason", None)

                if opt_in_submitted and payload.whatsapp_opt_in is True and not cur_opt_in:
                    # Enabling consent from opted-out state
                    if cur_out_reason == "PROVIDER_OPTOUT":
                        if actor.role != "admin":
                            raise AppException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail="Only admin can override a PROVIDER_OPTOUT status.",
                                error_code="FORBIDDEN",
                            )
                        if not payload.confirm_override_provider_optout:
                            raise AppException(
                                status_code=status.HTTP_409_CONFLICT,
                                detail="confirm_override_provider_optout=true is required to re-enable after PROVIDER_OPTOUT.",
                                error_code="PROVIDER_OPTOUT_OVERRIDE_REQUIRED",
                            )
                    eff_source, eff_note = _validate_opt_in_source_and_note(
                        payload.whatsapp_opt_in_source,
                        payload.whatsapp_opt_in_note,
                    )
                    consent_audit_meta = {
                        "previous_opt_in": False,
                        "previous_opt_out_reason": cur_out_reason,
                        "new_opt_in": True,
                        "new_opt_in_source": eff_source,
                    }
                    consent_audit_reason = (
                        "provider_optout_override"
                        if cur_out_reason == "PROVIDER_OPTOUT"
                        else "whatsapp_opt_in"
                    )
                    student.whatsapp_opt_in = True
                    student.whatsapp_opt_in_at = now_upd
                    student.whatsapp_opt_in_by = actor.id
                    student.whatsapp_opt_in_source = eff_source
                    student.whatsapp_opt_in_note = eff_note
                    student.whatsapp_opt_out_at = None
                    student.whatsapp_opt_out_reason = None
                    changed_fields.append("whatsapp_opt_in")
                elif opt_in_submitted and payload.whatsapp_opt_in is False and cur_opt_in:
                    # Manual opt-out
                    consent_audit_meta = {
                        "previous_opt_in": True,
                        "previous_opt_in_source": cur_source,
                        "new_opt_in": False,
                        "new_opt_out_reason": "MANUAL_OPTOUT",
                    }
                    consent_audit_reason = "manual_optout"
                    student.whatsapp_opt_in = False
                    student.whatsapp_opt_out_at = now_upd
                    student.whatsapp_opt_out_reason = "MANUAL_OPTOUT"
                    changed_fields.append("whatsapp_opt_in")
                elif cur_opt_in and (source_submitted or note_submitted):
                    new_source = payload.whatsapp_opt_in_source if source_submitted else cur_source
                    new_note = payload.whatsapp_opt_in_note if note_submitted else cur_note
                    if new_source != cur_source or new_note != cur_note:
                        eff_source, eff_note = _validate_opt_in_source_and_note(new_source, new_note)
                        consent_audit_meta = {
                            "previous_opt_in": True,
                            "previous_opt_in_source": cur_source,
                            "new_opt_in": True,
                            "new_opt_in_source": eff_source,
                        }
                        consent_audit_reason = "consent_metadata_updated"
                        student.whatsapp_opt_in_source = eff_source
                        student.whatsapp_opt_in_note = eff_note
                        changed_fields.append("whatsapp_opt_in_source")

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

            if student.monthly_fee_amount != old_fee or student.batch_id != old_batch_id:
                today_d = today_ist()
                current_month_start = date(today_d.year, today_d.month, 1)
                open_hist = (
                    await db.execute(
                        select(StudentFeeHistory)
                        .where(
                            StudentFeeHistory.student_id == student.id,
                            StudentFeeHistory.effective_to.is_(None),
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if open_hist is not None:
                    if open_hist.effective_from >= current_month_start:
                        open_hist.monthly_fee_amount = student.monthly_fee_amount
                        open_hist.batch_id = student.batch_id
                        open_hist.reason = "Student profile update"
                    else:
                        open_hist.effective_to = current_month_start - timedelta(days=1)
                        await db.flush()
                        db.add(
                            StudentFeeHistory(
                                institute_id=actor.institute_id,
                                student_id=student.id,
                                batch_id=student.batch_id,
                                monthly_fee_amount=student.monthly_fee_amount,
                                effective_from=current_month_start,
                                effective_to=None,
                                reason="Student profile update",
                                created_by=actor.id,
                                created_at=student.updated_at,
                            )
                        )
                else:
                    db.add(
                        StudentFeeHistory(
                            institute_id=actor.institute_id,
                            student_id=student.id,
                            batch_id=student.batch_id,
                            monthly_fee_amount=student.monthly_fee_amount,
                            effective_from=current_month_start,
                            effective_to=None,
                            reason="Student profile update",
                            created_by=actor.id,
                            created_at=student.updated_at,
                        )
                    )
                await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="student",
                entity_id=student.id,
                action=action,
                metadata={"changed_fields": changed_fields, "status": student.status},
            )
            if consent_audit_meta is not None:
                add_audit_log(
                    db,
                    actor=actor,
                    entity_type="student",
                    entity_id=student.id,
                    action="WHATSAPP_CONSENT_UPDATE",
                    reason=consent_audit_reason,
                    metadata=consent_audit_meta,
                )
    except IntegrityError as exc:
        raise _handle_student_integrity_error(exc) from exc

    return StudentUpdateResponse(
        id=student.id,
        student_code=student.student_code,
        full_name=student.full_name,
        parent_name=student.parent_name,
        parent_whatsapp=student.parent_whatsapp,
        batch_id=student.batch_id,
        batch_name=batch.batch_name,
        batch_academic_year=getattr(batch, "academic_year", None),
        monthly_fee_amount=student.monthly_fee_amount,
        billing_cycle_day=student.billing_cycle_day,
        enrollment_date=student.enrollment_date,
        status=cast(StudentStatusType, student.status),
        **_consent_fields(student),
        updated_by=student.updated_by,
        updated_at=student.updated_at,
    )


def _birthday_in_year(dob: date, year: int) -> date:
    day = 28 if (dob.month == 2 and dob.day == 29 and not calendar.isleap(year)) else dob.day
    return date(year, dob.month, day)


async def list_student_birthdays(
    db: AsyncSession,
    *,
    institute_id: UUID,
    days_ahead: int = 0,
) -> StudentBirthdaysResponse:
    """List active students in institute_id with birthdays in [today_ist, today_ist + days_ahead] (API-042)."""
    today = today_ist()
    end_date = today + timedelta(days=days_ahead)

    rows = (
        await db.execute(
            select(Student, Batch.batch_name, Batch.academic_year)
            .join(Batch, Student.batch_id == Batch.id)
            .where(
                Student.institute_id == institute_id,
                Student.status == "Active",
                Student.date_of_birth.is_not(None),
            )
            .order_by(Student.student_code.asc())
        )
    ).all()

    items: list[StudentBirthdayItem] = []
    for row in rows:
        stu, batch_name = row[0], row[1]
        batch_ay = row[2] if len(row) > 2 else None
        dob = stu.date_of_birth
        if dob is None:
            continue
        bday = _birthday_in_year(dob, today.year)
        if bday < today:
            bday = _birthday_in_year(dob, today.year + 1)
        if today <= bday <= end_date:
            items.append(
                StudentBirthdayItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    full_name=stu.full_name,
                    parent_name=stu.parent_name,
                    parent_whatsapp=stu.parent_whatsapp,
                    batch_id=stu.batch_id,
                    batch_name=batch_name,
                    batch_academic_year=batch_ay,
                    date_of_birth=dob,
                    birthday_date=bday,
                    turns_age=bday.year - dob.year,
                )
            )

    items.sort(key=lambda item: (item.birthday_date, item.student_code))

    if items:
        student_ids = [item.student_id for item in items]
        context_keys = {str(item.birthday_date.year) for item in items}
        log_rows = (
            await db.execute(
                select(MessageLog.student_id, MessageLog.context_key, MessageLog.sent_at).where(
                    MessageLog.institute_id == institute_id,
                    MessageLog.message_type == "birthday",
                    MessageLog.student_id.in_(student_ids),
                    MessageLog.context_key.in_(context_keys),
                )
            )
        ).all()
        log_map = {(sid, ctx): ts for sid, ctx, ts in log_rows}
        for item in items:
            item.last_sent_at = log_map.get((item.student_id, str(item.birthday_date.year)))

    return StudentBirthdaysResponse(today_date=today, days_ahead=days_ahead, items=items)


async def list_message_recipients(
    db: AsyncSession,
    *,
    institute_id: UUID,
    batch_id: UUID | None = None,
    message_type: str | None = None,
    context_key: str | None = None,
) -> MessageRecipientsResponse:
    """List institute-scoped student/parent WhatsApp messaging recipients (API-043)."""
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

    conditions = [Student.institute_id == institute_id]
    if batch_id is not None:
        conditions.append(Student.batch_id == batch_id)

    rows = (
        await db.execute(
            select(Student, Batch.batch_name, Batch.academic_year)
            .join(Batch, Student.batch_id == Batch.id)
            .where(*conditions)
            .order_by(Student.status.asc(), Student.student_code.asc(), Student.full_name.asc())
        )
    ).all()

    items = [
        MessageRecipientItem(
            student_id=row[0].id,
            student_code=row[0].student_code,
            full_name=row[0].full_name,
            parent_name=row[0].parent_name,
            parent_whatsapp=row[0].parent_whatsapp,
            batch_id=row[0].batch_id,
            batch_name=row[1],
            batch_academic_year=row[2] if len(row) > 2 else None,
            status=row[0].status,
        )
        for row in rows
    ]

    if items and message_type and context_key:
        student_ids = [item.student_id for item in items]
        log_rows = (
            await db.execute(
                select(MessageLog.student_id, MessageLog.sent_at).where(
                    MessageLog.institute_id == institute_id,
                    MessageLog.message_type == message_type.strip(),
                    MessageLog.context_key == context_key.strip(),
                    MessageLog.student_id.in_(student_ids),
                )
            )
        ).all()
        log_map = {sid: ts for sid, ts in log_rows}
        for item in items:
            item.last_sent_at = log_map.get(item.student_id)

    return MessageRecipientsResponse(items=items, total=len(items))


async def log_message_sent(
    db: AsyncSession, payload: MessageLogSentRequest, actor: User
) -> MessageLogSentResponse:
    """Upsert sent_at = NOW() in message_logs for (institute_id, student_id, message_type, context_key)."""
    now = now_ist()
    async with db.begin():
        student = (
            await db.execute(
                select(Student).where(
                    Student.id == payload.student_id,
                    Student.institute_id == actor.institute_id,
                )
            )
        ).scalar_one_or_none()
        if student is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Student not found.",
                error_code="STUDENT_NOT_FOUND",
            )

        existing = (
            await db.execute(
                select(MessageLog)
                .where(
                    MessageLog.institute_id == actor.institute_id,
                    MessageLog.student_id == student.id,
                    MessageLog.message_type == payload.message_type,
                    MessageLog.context_key == payload.context_key,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.sent_by = actor.id
            existing.sent_at = now
            existing.updated_at = now
            row = existing
        else:
            row = MessageLog(
                institute_id=actor.institute_id,
                student_id=student.id,
                message_type=payload.message_type,
                context_key=payload.context_key,
                sent_by=actor.id,
                sent_at=now,
                created_at=now,
                updated_at=now,
            )
            db.add(row)
        await db.flush()

    return MessageLogSentResponse(
        id=row.id,
        student_id=row.student_id,
        message_type=row.message_type,
        context_key=row.context_key,
        sent_by=row.sent_by,
        sent_at=row.sent_at,
    )


async def bulk_update_whatsapp_consent(
    db: AsyncSession,
    *,
    payload: BulkWhatsAppConsentRequest,
    actor: User,
) -> BulkWhatsAppConsentResponse:
    """Bulk opt-in WhatsApp consent for active students in a batch (API-077, REQ-004, REQ-030)."""
    institute_id = actor.institute_id
    if institute_id is None:
        raise AppException(status_code=403, error_code="FORBIDDEN", detail="Institute context required.")

    eff_source, eff_note = _validate_opt_in_source_and_note(
        payload.consent_source, payload.consent_note
    )
    now = now_ist()

    async with db.begin():
        batch = (
            await db.execute(
                select(Batch).where(
                    Batch.id == payload.batch_id,
                    Batch.institute_id == institute_id,
                )
            )
        ).scalar_one_or_none()
        if batch is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Batch not found.",
                error_code="BATCH_NOT_FOUND",
            )

        conditions = [
            Student.institute_id == institute_id,
            Student.batch_id == payload.batch_id,
            Student.status == "Active",
        ]
        if payload.student_ids is not None:
            if len(payload.student_ids) > 100:
                raise AppException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="student_ids cannot contain more than 100 items.",
                    error_code="VALIDATION_ERROR",
                )
            conditions.append(Student.id.in_(payload.student_ids))
        else:
            active_count = (
                await db.execute(select(func.count(Student.id)).where(*conditions))
            ).scalar_one()
            if active_count > 100:
                raise AppException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Batch has more than 100 active students; provide explicit student_ids (max 100).",
                    error_code="VALIDATION_ERROR",
                )

        students = list(
            (
                await db.execute(
                    select(Student)
                    .where(*conditions)
                    .order_by(Student.id.asc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )

        updated_count = 0
        skipped_provider_optout_count = 0
        already_opted_in_count = 0

        for student in students:
            if getattr(student, "whatsapp_opt_in", False):
                already_opted_in_count += 1
                continue
            if getattr(student, "whatsapp_opt_out_reason", None) == "PROVIDER_OPTOUT":
                skipped_provider_optout_count += 1
                continue

            prev_reason = getattr(student, "whatsapp_opt_out_reason", None)
            student.whatsapp_opt_in = True
            student.whatsapp_opt_in_at = now
            student.whatsapp_opt_in_by = actor.id
            student.whatsapp_opt_in_source = eff_source
            student.whatsapp_opt_in_note = eff_note
            student.whatsapp_opt_out_at = None
            student.whatsapp_opt_out_reason = None
            student.updated_by = actor.id
            student.updated_at = now
            updated_count += 1

            add_audit_log(
                db,
                actor=actor,
                entity_type="student",
                entity_id=student.id,
                action="WHATSAPP_CONSENT_UPDATE",
                reason="bulk_whatsapp_opt_in",
                metadata={
                    "batch_id": str(payload.batch_id),
                    "previous_opt_in": False,
                    "previous_opt_out_reason": prev_reason,
                    "new_opt_in": True,
                    "new_opt_in_source": eff_source,
                },
            )

    return BulkWhatsAppConsentResponse(
        batch_id=payload.batch_id,
        updated_count=updated_count,
        skipped_provider_optout_count=skipped_provider_optout_count,
        already_opted_in_count=already_opted_in_count,
    )
