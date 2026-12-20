"""StudentFeeHistory ORM model for month-granular effective-dated student fees."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class StudentFeeHistory(Base):
    """Effective-dated monthly fee rate history per student; open row has effective_to IS NULL."""

    __tablename__ = "student_fee_history"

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
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("batches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    monthly_fee_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    __table_args__ = (
        CheckConstraint("monthly_fee_amount >= 0", name="ck_student_fee_history_monthly_fee"),
        CheckConstraint(
            "EXTRACT(DAY FROM effective_from) = 1",
            name="ck_student_fee_history_effective_from",
        ),
        CheckConstraint(
            "effective_to IS NULL OR (effective_to >= effective_from "
            "AND effective_to = (DATE_TRUNC('month', effective_to) + INTERVAL '1 month - 1 day')::date)",
            name="ck_student_fee_history_effective_to",
        ),
        Index(
            "uq_student_fee_history_open",
            "student_id",
            unique=True,
            postgresql_where=text("effective_to IS NULL"),
        ),
        Index(
            "ix_student_fee_history_lookup",
            "institute_id",
            "student_id",
            "effective_from",
        ),
    )
