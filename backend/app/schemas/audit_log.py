"""Audit log viewer schemas (API-031)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class AuditLogItem(BaseModel):
    """Single immutable audit trail entry."""

    id: UUID
    actor_user_id: UUID
    actor_name: str
    actor_role: str
    entity_type: str
    entity_id: UUID
    entity_label: str | None = None
    action: str
    reason: str | None
    metadata_json: dict[str, Any]
    created_at: datetime


class AuditLogListResponse(BaseModel):
    """GET /api/v1/audit-logs paginated response (API-031)."""

    items: list[AuditLogItem]
    total: int
    page: int
    page_size: int
