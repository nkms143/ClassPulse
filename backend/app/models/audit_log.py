"""AuditLog ORM model."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AuditLog(Base):
    """Immutable append-only audit trail across all core mutations, viewable by admin only."""

    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    institute_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    updated_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    __table_args__ = (
        CheckConstraint(
            "actor_role IN ('super_admin', 'admin', 'operator', 'viewer', 'teacher')",
            name="ck_audit_logs_actor_role",
        ),
        CheckConstraint(
            "entity_type IN ('user', 'institute_settings', 'institute', 'batch', 'student', "
            "'attendance', 'fee_receipt', 'exam', 'exam_score', 'non_billing_month', 'rollover_run', "
            "'fee_head', 'student_fee_override', 'teacher_class_assignment', 'teacher_fee_head_permission', "
            "'notification')",
            name="ck_audit_logs_entity_type",
        ),
        CheckConstraint(
            "action IN ('CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID', "
            "'INSTITUTE_PROVISIONED', 'INSTITUTE_SELF_REGISTERED', 'INSTITUTE_ACTIVATED', 'INSTITUTE_SUSPENDED', "
            "'TRIAL_EXTENDED', 'PASSWORD_RESET', 'TEACHER_FLAGS_UPDATED', 'CLASS_ASSIGNED', 'CLASS_UNASSIGNED', "
            "'FEE_HEAD_PERMISSION_UPDATED', 'OVERRIDE_UPSERTED', 'INSTITUTE_TYPE_UPDATED', 'ROLLOVER_EXECUTED', "
            "'NOTIFICATION_SEND', 'NOTIFICATION_OPTOUT', 'WHATSAPP_CONSENT_UPDATE')",
            name="ck_audit_logs_action",
        ),
        Index("idx_audit_logs_entity", "entity_type", "entity_id"),
        Index("idx_audit_logs_actor_created", "actor_user_id", "created_at"),
        Index("idx_audit_logs_created_at", "created_at"),
        Index("idx_audit_logs_institute_created", "institute_id", "created_at"),
    )
