"""Exam and exam score management service (API-044..API-048, REQ-015, REQ-022)."""

from datetime import date
from decimal import Decimal
from typing import cast
from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import build_whatsapp_url, normalize_whitespace, now_ist
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.student import Student
from app.models.user import User
from app.schemas.attendance import AttendanceStatusType
from app.schemas.exam import (
    ExamCreateRequest,
    ExamCreateResponse,
    ExamListItem,
    ExamListResponse,
    ExamScoreAlertResponse,
    ExamScoreBulkItem,
    ExamScoreRosterItem,
    ExamScoresBulkRequest,
    ExamScoresBulkResponse,
    ExamScoresResponse,
    ExamSummaryInfo,
)
from app.services.audit_service import add_audit_log

TWO_PLACES = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES)


async def list_exams(
    db: AsyncSession,
    *,
    institute_id: UUID,
    batch_id: UUID | None,
    date_from: date | None,
    date_to: date | None,
    page: int,
    page_size: int,
) -> ExamListResponse:
    """List paginated exams scoped to institute_id with scored_count (API-044)."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="date_from cannot be after date_to.",
            error_code="INVALID_DATE_RANGE",
        )

    conditions = [Exam.institute_id == institute_id]
    if batch_id is not None:
        conditions.append(Exam.batch_id == batch_id)
    if date_from is not None:
        conditions.append(Exam.exam_date >= date_from)
    if date_to is not None:
        conditions.append(Exam.exam_date <= date_to)

    total = (await db.execute(select(func.count(Exam.id)).where(*conditions))).scalar_one()

    rows = (
        await db.execute(
            select(Exam, Batch.batch_name, Batch.academic_year)
            .join(Batch, Exam.batch_id == Batch.id)
            .where(*conditions)
            .order_by(Exam.exam_date.desc(), Exam.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    exam_ids = [row[0].id for row in rows]
    scored_counts: dict[UUID, int] = {}
    if exam_ids:
        count_rows = (
            await db.execute(
                select(ExamScore.exam_id, func.count(ExamScore.id))
                .where(
                    ExamScore.institute_id == institute_id,
                    ExamScore.exam_id.in_(exam_ids),
                )
                .group_by(ExamScore.exam_id)
            )
        ).all()
        scored_counts = {eid: int(cnt) for eid, cnt in count_rows}

    items = [
        ExamListItem(
            id=row[0].id,
            batch_id=row[0].batch_id,
            batch_name=row[1],
            batch_academic_year=row[2] if len(row) > 2 else None,
            exam_name=row[0].exam_name,
            exam_date=row[0].exam_date,
            max_marks=row[0].max_marks,
            scored_count=scored_counts.get(row[0].id, 0),
            created_at=row[0].created_at,
            updated_at=row[0].updated_at,
        )
        for row in rows
    ]
    return ExamListResponse(items=items, total=total, page=page, page_size=page_size)


async def create_exam(
    db: AsyncSession, payload: ExamCreateRequest, actor: User
) -> ExamCreateResponse:
    """Create an institute-scoped exam for an active batch with audit trail (API-045)."""
    cleaned_name = normalize_whitespace(payload.exam_name)
    max_marks = _q(payload.max_marks)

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

        now = now_ist()
        exam = Exam(
            institute_id=actor.institute_id,
            batch_id=batch.id,
            exam_name=cleaned_name,
            exam_date=payload.exam_date,
            max_marks=max_marks,
            created_by=actor.id,
            updated_by=actor.id,
            created_at=now,
            updated_at=now,
        )
        db.add(exam)
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="exam",
            entity_id=exam.id,
            action="CREATE",
            metadata={
                "batch_id": str(exam.batch_id),
                "exam_name": exam.exam_name,
                "exam_date": exam.exam_date.isoformat(),
                "max_marks": str(exam.max_marks),
            },
        )

    return ExamCreateResponse(
        id=exam.id,
        batch_id=exam.batch_id,
        batch_name=batch.batch_name,
        batch_academic_year=getattr(batch, "academic_year", None),
        exam_name=exam.exam_name,
        exam_date=exam.exam_date,
        max_marks=exam.max_marks,
        created_by=exam.created_by,
        updated_by=exam.updated_by,
        created_at=exam.created_at,
        updated_at=exam.updated_at,
    )


async def get_exam_scores(
    db: AsyncSession, exam_id: UUID, *, institute_id: UUID
) -> ExamScoresResponse:
    """Fetch exam metadata and student score roster scoped to institute_id (API-046)."""
    row = (
        await db.execute(
            select(Exam, Batch.batch_name, Batch.academic_year)
            .join(Batch, Exam.batch_id == Batch.id)
            .where(Exam.id == exam_id, Exam.institute_id == institute_id)
        )
    ).one_or_none()
    if row is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
            error_code="EXAM_NOT_FOUND",
        )
    exam, batch_name = row[0], row[1]
    batch_ay = row[2] if len(row) > 2 else None

    existing_scores = (
        await db.execute(
            select(ExamScore).where(
                ExamScore.exam_id == exam.id,
                ExamScore.institute_id == institute_id,
            )
        )
    ).scalars().all()
    score_by_student = {s.student_id: s for s in existing_scores}
    scored_student_ids = list(score_by_student.keys())

    roster_filter = (Student.batch_id == exam.batch_id) & (Student.status == "Active")
    if scored_student_ids:
        roster_filter = or_(roster_filter, Student.id.in_(scored_student_ids))

    students = (
        await db.execute(
            select(Student)
            .where(Student.institute_id == institute_id, roster_filter)
            .order_by(Student.student_code.asc(), Student.full_name.asc())
        )
    ).scalars().all()

    student_ids = [stu.id for stu in students]
    attendance_by_student: dict[UUID, str] = {}
    if student_ids:
        att_rows = (
            await db.execute(
                select(Attendance.student_id, Attendance.status).where(
                    Attendance.institute_id == institute_id,
                    Attendance.attendance_date == exam.exam_date,
                    Attendance.student_id.in_(student_ids),
                )
            )
        ).all()
        attendance_by_student = {sid: st for sid, st in att_rows}

    items: list[ExamScoreRosterItem] = []
    for stu in students:
        sc = score_by_student.get(stu.id)
        items.append(
            ExamScoreRosterItem(
                id=sc.id if sc is not None else None,
                student_id=stu.id,
                student_code=stu.student_code,
                student_name=stu.full_name,
                parent_whatsapp=stu.parent_whatsapp,
                marks_obtained=sc.marks_obtained if sc is not None else None,
                is_absent=sc.is_absent if sc is not None else False,
                remarks=sc.remarks if sc is not None else None,
                alert_sent=sc.alert_sent if sc is not None else False,
                alert_sent_at=sc.alert_sent_at if sc is not None else None,
                attendance_status=cast(
                    AttendanceStatusType | None, attendance_by_student.get(stu.id)
                ),
                updated_at=sc.updated_at if sc is not None else None,
            )
        )

    return ExamScoresResponse(
        exam=ExamSummaryInfo(
            id=exam.id,
            batch_id=exam.batch_id,
            batch_name=batch_name,
            batch_academic_year=batch_ay,
            exam_name=exam.exam_name,
            exam_date=exam.exam_date,
            max_marks=exam.max_marks,
        ),
        items=items,
    )


async def bulk_upsert_exam_scores(
    db: AsyncSession,
    exam_id: UUID,
    payload: ExamScoresBulkRequest,
    actor: User,
) -> ExamScoresBulkResponse:
    """Atomically upsert bulk student exam scores ordered by str(student_id) (API-047)."""
    # Deduplicate by student_id (last write wins) and sort deterministically to prevent deadlocks
    deduped = {r.student_id: r for r in payload.scores}
    sorted_records = [deduped[sid] for sid in sorted(deduped.keys(), key=str)]
    sorted_student_ids = [r.student_id for r in sorted_records]

    async with db.begin():
        exam = (
            await db.execute(
                select(Exam)
                .where(Exam.id == exam_id, Exam.institute_id == actor.institute_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if exam is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Exam not found.",
                error_code="EXAM_NOT_FOUND",
            )

        for rec in sorted_records:
            if _q(rec.marks_obtained) > _q(exam.max_marks):
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="marks_obtained exceeds exam.max_marks.",
                    error_code="MARKS_EXCEED_MAX_MARKS",
                )

        students = (
            await db.execute(
                select(Student)
                .where(
                    Student.institute_id == actor.institute_id,
                    Student.id.in_(sorted_student_ids),
                )
                .order_by(Student.id.asc())
                .with_for_update()
            )
        ).scalars().all()
        student_map = {s.id: s for s in students}
        for sid in sorted_student_ids:
            stu = student_map.get(sid)
            if stu is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student not found.",
                    error_code="STUDENT_NOT_FOUND",
                )
            if stu.batch_id != exam.batch_id:
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Student does not belong to the exam batch.",
                    error_code="STUDENT_BATCH_MISMATCH",
                )

        existing_scores = (
            await db.execute(
                select(ExamScore)
                .where(
                    ExamScore.institute_id == actor.institute_id,
                    ExamScore.exam_id == exam.id,
                    ExamScore.student_id.in_(sorted_student_ids),
                )
                .order_by(ExamScore.student_id.asc())
                .with_for_update()
            )
        ).scalars().all()
        existing_map = {s.student_id: s for s in existing_scores}

        now = now_ist()
        upserted: list[ExamScore] = []
        for rec in sorted_records:
            cleaned_remarks = (
                normalize_whitespace(rec.remarks) if rec.remarks and rec.remarks.strip() else None
            )
            marks_val = _q(rec.marks_obtained)
            row = existing_map.get(rec.student_id)
            if row is not None:
                row.marks_obtained = marks_val
                row.is_absent = rec.is_absent
                row.remarks = cleaned_remarks
                row.updated_by = actor.id
                row.updated_at = now
                upserted.append(row)
            else:
                row = ExamScore(
                    institute_id=actor.institute_id,
                    exam_id=exam.id,
                    student_id=rec.student_id,
                    marks_obtained=marks_val,
                    is_absent=rec.is_absent,
                    remarks=cleaned_remarks,
                    alert_sent=False,
                    alert_sent_at=None,
                    created_by=actor.id,
                    updated_by=actor.id,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                upserted.append(row)

        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="exam_score",
            entity_id=exam.id,
            action="BULK_UPSERT",
            metadata={"exam_id": str(exam.id), "updated_count": len(upserted)},
        )

    return ExamScoresBulkResponse(
        exam_id=exam.id,
        updated_count=len(upserted),
        items=[
            ExamScoreBulkItem(
                id=r.id,
                student_id=r.student_id,
                marks_obtained=r.marks_obtained,
                is_absent=r.is_absent,
                remarks=r.remarks,
                alert_sent=r.alert_sent,
                alert_sent_at=r.alert_sent_at,
                updated_at=r.updated_at,
            )
            for r in upserted
        ],
    )


async def mark_exam_score_alert_sent(
    db: AsyncSession,
    exam_id: UUID,
    student_id: UUID,
    actor: User,
) -> ExamScoreAlertResponse:
    """Mark exam score parent WhatsApp alert as sent and return formatted wa.me URL (API-048)."""
    async with db.begin():
        exam = (
            await db.execute(
                select(Exam).where(Exam.id == exam_id, Exam.institute_id == actor.institute_id)
            )
        ).scalar_one_or_none()
        if exam is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Exam not found.",
                error_code="EXAM_NOT_FOUND",
            )

        score = (
            await db.execute(
                select(ExamScore)
                .where(
                    ExamScore.exam_id == exam_id,
                    ExamScore.student_id == student_id,
                    ExamScore.institute_id == actor.institute_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if score is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Exam score not found.",
                error_code="EXAM_SCORE_NOT_FOUND",
            )

        student = (
            await db.execute(
                select(Student).where(
                    Student.id == student_id,
                    Student.institute_id == actor.institute_id,
                )
            )
        ).scalar_one()

        now = now_ist()
        score.alert_sent = True
        score.alert_sent_at = now
        score.updated_by = actor.id
        score.updated_at = now
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="exam_score",
            entity_id=score.id,
            action="ALERT_SENT",
            metadata={
                "exam_id": str(exam.id),
                "student_id": str(student.id),
                "exam_name": exam.exam_name,
            },
        )

    if score.is_absent:
        message = (
            f"Dear {student.parent_name}, {student.full_name} ({student.student_code}) "
            f"was marked Absent for {exam.exam_name} held on {exam.exam_date.isoformat()}."
        )
    else:
        message = (
            f"Dear {student.parent_name}, {student.full_name} ({student.student_code}) "
            f"scored {score.marks_obtained}/{exam.max_marks} in {exam.exam_name} "
            f"held on {exam.exam_date.isoformat()}."
        )
    whatsapp_url = build_whatsapp_url(student.parent_whatsapp, message)

    assert score.alert_sent_at is not None
    return ExamScoreAlertResponse(
        exam_id=exam.id,
        student_id=student.id,
        alert_sent=True,
        alert_sent_at=score.alert_sent_at,
        whatsapp_url=whatsapp_url,
    )
