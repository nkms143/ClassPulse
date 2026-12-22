"""Daily attendance marking, log viewing, and WhatsApp absent alert service (REQ-006, REQ-007, REQ-008, REQ-015)."""

from datetime import date, timedelta
from typing import cast
from uuid import UUID

from fastapi import status
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import build_whatsapp_url, now_ist, today_ist
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.student import Student
from app.models.teacher_assignment import TeacherClassAssignment
from app.models.user import User
from app.schemas.attendance import (
    AbsentAlertResponse,
    AttendanceBulkRecordResponse,
    AttendanceBulkRequest,
    AttendanceBulkResponse,
    AttendanceListItem,
    AttendanceListResponse,
    AttendanceSheetResponse,
    AttendanceSheetStudentItem,
    AttendanceStatusType,
)
from app.services.audit_service import add_audit_log


async def get_attendance_sheet(
    db: AsyncSession,
    *,
    batch_id: UUID,
    attendance_date: date,
    actor: User,
) -> AttendanceSheetResponse:
    """Load Active students for a batch & date defaulted to Present unless saved (API-015)."""
    today = today_ist()
    if attendance_date > today:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Future attendance dates are not allowed.",
            error_code="FUTURE_ATTENDANCE_DATE",
        )

    batch = (
        await db.execute(
            select(Batch).where(Batch.id == batch_id, Batch.institute_id == actor.institute_id)
        )
    ).scalar_one_or_none()
    if batch is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch not found.",
            error_code="BATCH_NOT_FOUND",
        )

    if actor.role == "teacher":
        assigned = (
            await db.execute(
                select(TeacherClassAssignment.id).where(
                    TeacherClassAssignment.institute_id == actor.institute_id,
                    TeacherClassAssignment.user_id == actor.id,
                    TeacherClassAssignment.batch_id == batch_id,
                )
            )
        ).scalar_one_or_none()
        if assigned is None:
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not assigned to this class.",
                error_code="FORBIDDEN",
            )

    is_editable = True
    if actor.role == "viewer":
        is_editable = False
    elif actor.role in ("operator", "teacher") and attendance_date < (today - timedelta(days=1)):
        is_editable = False

    batch_start_date = getattr(batch, "start_date", None)
    if batch_start_date is not None and attendance_date < batch_start_date:
        students = []
    else:
        students = (
            await db.execute(
                select(Student)
                .where(
                    Student.institute_id == actor.institute_id,
                    Student.batch_id == batch_id,
                    Student.status == "Active",
                    Student.enrollment_date <= attendance_date,
                )
                .order_by(Student.student_code.asc(), Student.full_name.asc())
            )
        ).scalars().all()

    existing_rows = (
        await db.execute(
            select(Attendance).where(
                Attendance.institute_id == actor.institute_id,
                Attendance.batch_id == batch_id,
                Attendance.attendance_date == attendance_date,
            )
        )
    ).scalars().all()
    existing_by_student = {row.student_id: row for row in existing_rows}

    items: list[AttendanceSheetStudentItem] = []
    for st in students:
        att = existing_by_student.get(st.id)
        items.append(
            AttendanceSheetStudentItem(
                student_id=st.id,
                student_code=st.student_code,
                full_name=st.full_name,
                parent_name=st.parent_name,
                parent_whatsapp=st.parent_whatsapp,
                attendance_id=att.id if att else None,
                attendance_code=att.attendance_code if att else None,
                status=cast(AttendanceStatusType, att.status if att else "Present"),
                is_saved=att is not None,
                alert_sent=att.alert_sent if att else False,
            )
        )

    return AttendanceSheetResponse(
        batch_id=batch.id,
        batch_name=batch.batch_name,
        batch_academic_year=getattr(batch, "academic_year", None),
        attendance_date=attendance_date,
        is_editable=is_editable,
        students=items,
    )


async def bulk_upsert_attendance(
    db: AsyncSession,
    payload: AttendanceBulkRequest,
    actor: User,
) -> AttendanceBulkResponse:
    """Atomically upsert daily attendance for a batch and date with date-window RBAC (API-016)."""
    today = today_ist()
    if payload.attendance_date > today:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Future attendance dates are not allowed.",
            error_code="FUTURE_ATTENDANCE_DATE",
        )

    if actor.role in ("operator", "teacher") and payload.attendance_date < (today - timedelta(days=1)):
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operators and teachers may only mark or edit attendance for today and yesterday.",
            error_code="DATE_WINDOW_FORBIDDEN",
        )

    async with db.begin():
        batch = (
            await db.execute(
                select(Batch).where(
                    Batch.id == payload.batch_id, Batch.institute_id == actor.institute_id
                )
            )
        ).scalar_one_or_none()
        if batch is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Batch not found.",
                error_code="BATCH_NOT_FOUND",
            )
        if actor.role == "teacher":
            assigned = (
                await db.execute(
                    select(TeacherClassAssignment.id).where(
                        TeacherClassAssignment.institute_id == actor.institute_id,
                        TeacherClassAssignment.user_id == actor.id,
                        TeacherClassAssignment.batch_id == payload.batch_id,
                    )
                )
            ).scalar_one_or_none()
            if assigned is None:
                raise AppException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not assigned to this class.",
                    error_code="FORBIDDEN",
                )

        sorted_records = sorted(payload.records, key=lambda rec: str(rec.student_id))
        requested_ids = [rec.student_id for rec in sorted_records]
        students = (
            await db.execute(
                select(Student).where(
                    Student.id.in_(requested_ids),
                    Student.institute_id == actor.institute_id,
                )
            )
        ).scalars().all()
        students_by_id = {st.id: st for st in students}

        if len(students_by_id) != len(requested_ids):
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more students were not found.",
                error_code="STUDENT_NOT_FOUND",
            )

        batch_start_date = getattr(batch, "start_date", None)
        if batch_start_date is not None and payload.attendance_date < batch_start_date:
            raise AppException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Attendance date cannot be earlier than student enrollment date",
                error_code="ATTENDANCE_BEFORE_ENROLLMENT",
            )

        for st in students:
            if st.batch_id != payload.batch_id:
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Student {st.student_code} does not belong to the specified batch.",
                    error_code="STUDENT_BATCH_MISMATCH",
                )
            if st.status != "Active":
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Student {st.student_code} is Inactive and cannot be marked.",
                    error_code="INACTIVE_STUDENT",
                )
            enrollment_date = getattr(st, "enrollment_date", None)
            if enrollment_date is not None and payload.attendance_date < enrollment_date:
                raise AppException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Attendance date cannot be earlier than student enrollment date",
                    error_code="ATTENDANCE_BEFORE_ENROLLMENT",
                )

        now = now_ist()
        date_str = payload.attendance_date.strftime("%Y%m%d")
        values_to_upsert = []
        for rec in sorted_records:
            seq_val = (await db.execute(text("SELECT nextval('attendance_code_seq')"))).scalar_one()
            att_code = f"ATT-{date_str}-{int(seq_val):05d}"
            values_to_upsert.append(
                {
                    "institute_id": actor.institute_id,
                    "attendance_code": att_code,
                    "attendance_date": payload.attendance_date,
                    "batch_id": payload.batch_id,
                    "student_id": rec.student_id,
                    "status": rec.status,
                    "marked_by": actor.id,
                    "alert_sent": False,
                    "alert_sent_at": None,
                    "created_by": actor.id,
                    "updated_by": actor.id,
                    "created_at": now,
                    "updated_at": now,
                }
            )

        insert_stmt = pg_insert(Attendance).values(values_to_upsert)
        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=["student_id", "attendance_date"],
            set_={
                "batch_id": insert_stmt.excluded.batch_id,
                "status": insert_stmt.excluded.status,
                "marked_by": insert_stmt.excluded.marked_by,
                "updated_by": insert_stmt.excluded.updated_by,
                "updated_at": insert_stmt.excluded.updated_at,
            },
        ).returning(Attendance)

        upserted_rows = (await db.execute(upsert_stmt)).scalars().all()

        response_records: list[AttendanceBulkRecordResponse] = []
        for att in upserted_rows:
            st = students_by_id[att.student_id]
            add_audit_log(
                db,
                actor=actor,
                entity_type="attendance",
                entity_id=att.id,
                action="BULK_UPSERT",
                metadata={
                    "batch_id": str(att.batch_id),
                    "student_id": str(att.student_id),
                    "attendance_date": att.attendance_date.isoformat(),
                    "status": att.status,
                },
            )
            response_records.append(
                AttendanceBulkRecordResponse(
                    id=att.id,
                    attendance_code=att.attendance_code,
                    student_id=att.student_id,
                    student_code=st.student_code,
                    full_name=st.full_name,
                    status=cast(AttendanceStatusType, att.status),
                    alert_sent=att.alert_sent,
                    marked_by=att.marked_by,
                    updated_at=att.updated_at,
                )
            )

    return AttendanceBulkResponse(
        batch_id=payload.batch_id,
        attendance_date=payload.attendance_date,
        total_processed=len(response_records),
        records=response_records,
    )


async def list_attendance_logs(
    db: AsyncSession,
    *,
    institute_id: UUID,
    date_from: date | None,
    date_to: date | None,
    batch_id: UUID | None,
    student_id: UUID | None,
    status_filter: str | None,
    alert_sent: bool | None,
    page: int,
    page_size: int,
    teacher_id: UUID | None = None,
) -> AttendanceListResponse:
    """List searchable, filterable attendance history scoped to institute_id (API-017)."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="date_from cannot be after date_to.",
            error_code="INVALID_DATE_RANGE",
        )

    conditions = [Attendance.institute_id == institute_id]
    if teacher_id is not None:
        assigned_batch_ids = (
            await db.execute(
                select(TeacherClassAssignment.batch_id).where(
                    TeacherClassAssignment.institute_id == institute_id,
                    TeacherClassAssignment.user_id == teacher_id,
                )
            )
        ).scalars().all()
        if batch_id is not None and batch_id not in assigned_batch_ids:
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not assigned to this class.",
                error_code="FORBIDDEN",
            )
        if not assigned_batch_ids:
            return AttendanceListResponse(items=[], total=0, page=page, page_size=page_size)
        conditions.append(Attendance.batch_id.in_(assigned_batch_ids))
    if date_from is not None:
        conditions.append(Attendance.attendance_date >= date_from)
    if date_to is not None:
        conditions.append(Attendance.attendance_date <= date_to)
    if batch_id is not None:
        conditions.append(Attendance.batch_id == batch_id)
    if student_id is not None:
        conditions.append(Attendance.student_id == student_id)
    if status_filter is not None:
        conditions.append(Attendance.status == status_filter)
    if alert_sent is not None:
        conditions.append(Attendance.alert_sent == alert_sent)

    total = (await db.execute(select(func.count(Attendance.id)).where(*conditions))).scalar_one()

    stmt = (
        select(
            Attendance,
            Batch.batch_name,
            Student.student_code,
            Student.full_name,
            Student.parent_whatsapp,
            User.full_name.label("marked_by_name"),
            Batch.academic_year,
        )
        .join(Batch, Attendance.batch_id == Batch.id)
        .join(Student, Attendance.student_id == Student.id)
        .join(User, Attendance.marked_by == User.id)
        .where(*conditions)
        .order_by(Attendance.attendance_date.desc(), Student.student_code.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()

    items = [
        AttendanceListItem(
            id=row[0].id,
            attendance_code=row[0].attendance_code,
            attendance_date=row[0].attendance_date,
            batch_id=row[0].batch_id,
            batch_name=row[1],
            batch_academic_year=row[6] if len(row) > 6 else None,
            student_id=row[0].student_id,
            student_code=row[2],
            student_name=row[3],
            parent_whatsapp=row[4],
            status=row[0].status,
            marked_by=row[0].marked_by,
            marked_by_name=row[5],
            alert_sent=row[0].alert_sent,
            alert_sent_at=row[0].alert_sent_at,
            updated_at=row[0].updated_at,
        )
        for row in rows
    ]
    return AttendanceListResponse(items=items, total=total, page=page, page_size=page_size)


async def send_absent_alert(
    db: AsyncSession, attendance_id: UUID, actor: User
) -> AbsentAlertResponse:
    """Mark alert_sent = True on an Absent attendance record and return wa.me URL (API-018)."""
    async with db.begin():
        row = (
            await db.execute(
                select(Attendance, Student, Batch)
                .join(Student, Attendance.student_id == Student.id)
                .join(Batch, Attendance.batch_id == Batch.id)
                .where(
                    Attendance.id == attendance_id,
                    Attendance.institute_id == actor.institute_id,
                )
                .with_for_update(of=Attendance)
            )
        ).one_or_none()

        if row is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
                error_code="ATTENDANCE_NOT_FOUND",
            )

        att, student, batch = row
        if actor.role == "teacher":
            assigned = (
                await db.execute(
                    select(TeacherClassAssignment.id).where(
                        TeacherClassAssignment.institute_id == actor.institute_id,
                        TeacherClassAssignment.user_id == actor.id,
                        TeacherClassAssignment.batch_id == att.batch_id,
                    )
                )
            ).scalar_one_or_none()
            if assigned is None:
                raise AppException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not assigned to this class.",
                    error_code="FORBIDDEN",
                )
        if att.status != "Absent":
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Absent alert can only be generated when attendance status is 'Absent'.",
                error_code="ATTENDANCE_NOT_ABSENT",
            )

        now = now_ist()
        att.alert_sent = True
        att.alert_sent_at = now
        att.updated_by = actor.id
        att.updated_at = now
        await db.flush()

        message = (
            f"Dear {student.parent_name}, {student.full_name} ({student.student_code}) "
            f"was marked Absent for {batch.batch_name} on {att.attendance_date.strftime('%d-%m-%Y')}."
        )
        whatsapp_url = build_whatsapp_url(student.parent_whatsapp, message)

        add_audit_log(
            db,
            actor=actor,
            entity_type="attendance",
            entity_id=att.id,
            action="ALERT_SENT",
            metadata={
                "student_id": str(student.id),
                "attendance_date": att.attendance_date.isoformat(),
            },
        )

    return AbsentAlertResponse(
        attendance_id=att.id,
        alert_sent=att.alert_sent,
        alert_sent_at=att.alert_sent_at,
        whatsapp_url=whatsapp_url,
    )
