"""NotificationLog ORM model (v3.2.0 MSG91 WhatsApp notifications)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class NotificationLog(Base):
    """Text-only MSG91 WhatsApp pilot notification dispatch and webhook delivery status log."""

    __tablename__ = "notification_logs"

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
    student_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attendance_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("attendance.id", ondelete="RESTRICT"),
        nullable=True,
    )
    exam_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("exams.id", ondelete="RESTRICT"),
        nullable=True,
    )
    receipt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("fee_receipts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    payment_group_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    receipt_ids_json: Mapped[list[str] | dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, default="whatsapp", server_default=text("'whatsapp'")
    )
    provider: Mapped[str] = mapped_column(
        String(20), nullable=False, default="msg91", server_default=text("'msg91'")
    )
    template_type: Mapped[str] = mapped_column(String(40), nullable=False)
    template_name: Mapped[str] = mapped_column(String(100), nullable=False)
    context_key: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    source_score_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_result_text: Mapped[str | None] = mapped_column(String(40), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    recipient_last4: Mapped[str] = mapped_column(CHAR(4), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    attempt_no: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_provider_event_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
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
        CheckConstraint("channel IN ('whatsapp')", name="ck_notification_logs_channel"),
        CheckConstraint("provider IN ('msg91')", name="ck_notification_logs_provider"),
        CheckConstraint(
            "template_type IN ('absent_inform', 'marks_secured', 'fee_receipt')",
            name="ck_notification_logs_template_type",
        ),
        CheckConstraint("version >= 1", name="ck_notification_logs_version"),
        CheckConstraint(
            "recipient_last4 ~ '^[0-9]{4}$'",
            name="ck_notification_logs_recipient_last4",
        ),
        CheckConstraint(
            "status IN ('queued', 'sent', 'delivered', 'read', 'failed')",
            name="ck_notification_logs_status",
        ),
        CheckConstraint("attempt_no >= 1", name="ck_notification_logs_attempt_no"),
        Index(
            "uq_notification_logs_inst_idem",
            "institute_id",
            "idempotency_key",
            unique=True,
        ),
        Index(
            "uq_notification_logs_active_dedupe",
            "institute_id",
            "student_id",
            "template_type",
            "context_key",
            unique=True,
            postgresql_where=text("status IN ('queued', 'sent', 'delivered', 'read')"),
        ),
        Index(
            "uq_notification_logs_provider_msg_id",
            "provider",
            "provider_message_id",
            unique=True,
            postgresql_where=text("provider_message_id IS NOT NULL"),
        ),
        Index(
            "idx_notification_logs_inst_student_created",
            "institute_id",
            "student_id",
            text("created_at DESC"),
        ),
        Index(
            "idx_notification_logs_exam",
            "exam_id",
            postgresql_where=text("exam_id IS NOT NULL"),
        ),
        Index(
            "idx_notification_logs_attendance",
            "attendance_id",
            postgresql_where=text("attendance_id IS NOT NULL"),
        ),
        Index(
            "idx_notification_logs_payment_group",
            "payment_group_key",
            postgresql_where=text("payment_group_key IS NOT NULL"),
        ),
    )
