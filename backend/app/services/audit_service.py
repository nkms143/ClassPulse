"""Immutable append-only audit trail service (REQ-015, REQ-017)."""

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import ist_day_bounds_to_utc, now_ist
from app.models.audit_log import AuditLog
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

    items = [
        AuditLogItem(
            id=entry.id,
            actor_user_id=entry.actor_user_id,
            actor_name=actor_name,
            actor_role=entry.actor_role,
            entity_type=entry.entity_type,
            entity_id=entry.entity_id,
            action=entry.action,
            reason=entry.reason,
            metadata_json=entry.metadata_json,
            created_at=entry.created_at,
        )
        for entry, actor_name in rows
    ]
    return AuditLogListResponse(items=items, total=total, page=page, page_size=page_size)
