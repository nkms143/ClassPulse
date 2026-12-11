"""Admin-only audit log viewer route (API-031, REQ-015)."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.audit_log import AuditLogListResponse
from app.schemas.common import AuditActionType, AuditEntityType
from app.services.audit_service import list_audit_logs

router = APIRouter(prefix="/audit-logs", tags=["Audit Logs"])


@router.get("", response_model=AuditLogListResponse, status_code=status.HTTP_200_OK)
async def get_audit_logs(
    entity_type: AuditEntityType | None = Query(default=None),
    actor_user_id: UUID | None = Query(default=None),
    action: AuditActionType | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> AuditLogListResponse:
    """Query immutable audit logs (admin-only) (REQ-015, REQ-017, API-031)."""
    return await list_audit_logs(
        db,
        institute_id=current_user.institute_id,
        entity_type=entity_type,
        actor_user_id=actor_user_id,
        action=action,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
