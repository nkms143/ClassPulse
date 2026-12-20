"""RolloverRun and StudentPromotion ORM models for academic year rollover."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RolloverRun(Base):
    """Idempotent academic year rollover execution record per institute."""

    __tablename__ = "rollover_runs"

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
    from_academic_year: Mapped[str] = mapped_column(String(7), nullable=False)
    to_academic_year: Mapped[str] = mapped_column(String(7), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    options: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('preview', 'running', 'completed', 'failed')",
            name="ck_rollover_runs_status",
        ),
        Index(
            "uq_rollover_runs_inst_idempotency",
            "institute_id",
            "idempotency_key",
            unique=True,
        ),
    )


class StudentPromotion(Base):
    """Per-student promotion, retention, graduation, or dropout audit record."""

    __tablename__ = "student_promotions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("rollover_runs.id", ondelete="RESTRICT"),
        nullable=False,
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
    from_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("batches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    to_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("batches.id", ondelete="RESTRICT"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    from_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    to_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    __table_args__ = (
        CheckConstraint(
            "action IN ('promote', 'retain', 'graduate', 'dropout')",
            name="ck_student_promotions_action",
        ),
        CheckConstraint("from_fee >= 0", name="ck_student_promotions_from_fee"),
        CheckConstraint("to_fee IS NULL OR to_fee >= 0", name="ck_student_promotions_to_fee"),
        Index("idx_student_promotions_run", "run_id"),
        Index("idx_student_promotions_inst_student", "institute_id", "student_id"),
    )
