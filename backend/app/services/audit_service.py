"""Immutable append-only audit trail service (REQ-015, REQ-017)."""

from collections import defaultdict
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import ist_day_bounds_to_utc, now_ist
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.fee_receipt import FeeReceipt
from app.models.student import Student
from app.models.user import User
from app.schemas.audit_log import AuditLogItem, AuditLogListResponse


def add_audit_log(
    db: AsyncSession,
    *,
    actor: User,
    entity_type: str,
    entity_id: UUID,
    action: str,
    institute_id: UUID | None = None,
    reason: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Append an immutable audit log entry within the active database transaction."""
    resolved_institute_id = institute_id if institute_id is not None else actor.institute_id
    if resolved_institute_id is None:
        raise ValueError("institute_id is required when writing audit_logs")

    now = now_ist()
    entry = AuditLog(
        institute_id=resolved_institute_id,
        actor_user_id=actor.id,
        actor_role=actor.role,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        reason=reason,
        metadata_json=metadata or {},
        created_by=actor.id,
        updated_by=actor.id,
        created_at=now,
        updated_at=now,
    )
    db.add(entry)
    return entry


async def list_audit_logs(
    db: AsyncSession,
    *,
    institute_id: UUID,
    entity_type: str | None,
    actor_user_id: UUID | None,
    action: str | None,
    date_from: date | None,
    date_to: date | None,
    page: int,
    page_size: int,
) -> AuditLogListResponse:
    """Query paginated audit logs scoped to current_user.institute_id (API-031)."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="date_from cannot be after date_to.",
            error_code="INVALID_DATE_RANGE",
        )

    conditions = [AuditLog.institute_id == institute_id]
    if entity_type is not None:
        conditions.append(AuditLog.entity_type == entity_type)
    if actor_user_id is not None:
        conditions.append(AuditLog.actor_user_id == actor_user_id)
    if action is not None:
        conditions.append(AuditLog.action == action)
    if date_from is not None:
        start_utc, _ = ist_day_bounds_to_utc(date_from)
        conditions.append(AuditLog.created_at >= start_utc)
    if date_to is not None:
        _, end_utc = ist_day_bounds_to_utc(date_to)
        conditions.append(AuditLog.created_at < end_utc)

    total = (await db.execute(select(func.count(AuditLog.id)).where(*conditions))).scalar_one()

    stmt = (
        select(AuditLog, User.full_name)
        .join(User, AuditLog.actor_user_id == User.id)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()
    entries = [entry for entry, _ in rows]
    entity_labels = await _resolve_entity_labels(
        db, institute_id=institute_id, entries=entries
    )

    items = [
        AuditLogItem(
            id=entry.id,
            actor_user_id=entry.actor_user_id,
            actor_name=actor_name,
            actor_role=entry.actor_role,
            entity_type=entry.entity_type,
            entity_id=entry.entity_id,
            entity_label=entity_labels.get((entry.entity_type, entry.entity_id)),
            action=entry.action,
            reason=entry.reason,
            metadata_json=entry.metadata_json,
            created_at=entry.created_at,
        )
        for entry, actor_name in rows
    ]
    return AuditLogListResponse(items=items, total=total, page=page, page_size=page_size)


async def _resolve_entity_labels(
    db: AsyncSession,
    *,
    institute_id: UUID,
    entries: list[AuditLog],
) -> dict[tuple[str, UUID], str]:
    """Batch-resolve human-readable entity labels in one query per entity_type."""
    ids_by_type: dict[str, set[UUID]] = defaultdict(set)
    for entry in entries:
        ids_by_type[entry.entity_type].add(entry.entity_id)

    labels: dict[tuple[str, UUID], str] = {}

    if student_ids := ids_by_type.get("student"):
        stu_rows = (
            await db.execute(
                select(Student.id, Student.full_name, Student.student_code).where(
                    Student.institute_id == institute_id,
                    Student.id.in_(student_ids),
                )
            )
        ).all()
        for row in stu_rows:
            if len(row) == 3 and not isinstance(row[0], AuditLog):
                sid, full_name, student_code = row
                labels[("student", sid)] = f"{full_name} ({student_code})"

    if receipt_ids := ids_by_type.get("fee_receipt"):
        rcpt_rows = (
            await db.execute(
                select(FeeReceipt.id, FeeReceipt.receipt_no, FeeReceipt.amount_paid).where(
                    FeeReceipt.institute_id == institute_id,
                    FeeReceipt.id.in_(receipt_ids),
                )
            )
        ).all()
        for row in rcpt_rows:
            if len(row) == 3 and not isinstance(row[0], AuditLog):
                rid, receipt_no, amount_paid = row
                labels[("fee_receipt", rid)] = f"{receipt_no} (₹{amount_paid:.2f})"

    if batch_ids := ids_by_type.get("batch"):
        batch_rows = (
            await db.execute(
                select(Batch.id, Batch.batch_name).where(
                    Batch.institute_id == institute_id,
                    Batch.id.in_(batch_ids),
                )
            )
        ).all()
        for row in batch_rows:
            if len(row) == 2 and not isinstance(row[0], AuditLog):
                bid, batch_name = row
                labels[("batch", bid)] = batch_name

    if user_ids := ids_by_type.get("user"):
        user_rows = (
            await db.execute(
                select(User.id, User.full_name, User.role).where(
                    User.institute_id == institute_id,
                    User.id.in_(user_ids),
                )
            )
        ).all()
        for row in user_rows:
            if len(row) == 3 and not isinstance(row[0], AuditLog):
                uid, full_name, role = row
                labels[("user", uid)] = f"{full_name} ({role})"

    if exam_ids := ids_by_type.get("exam"):
        exam_rows = (
            await db.execute(
                select(Exam.id, Exam.exam_name).where(
                    Exam.institute_id == institute_id,
                    Exam.id.in_(exam_ids),
                )
            )
        ).all()
        for row in exam_rows:
            if len(row) == 2 and not isinstance(row[0], AuditLog):
                eid, exam_name = row
                labels[("exam", eid)] = exam_name

    return labels
