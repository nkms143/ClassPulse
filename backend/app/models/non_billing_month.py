"""NonBillingMonth ORM model for institute-wide or batch-specific holiday/vacation months."""

import uuid
from datetime import datetime

from sqlalchemy import CHAR, CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class NonBillingMonth(Base):
    """Non-billing (holiday/vacation) month excluded from fee due and overdue calculations."""

    __tablename__ = "non_billing_months"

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
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("batches.id", ondelete="RESTRICT"),
        nullable=True,
    )
    academic_year: Mapped[str] = mapped_column(String(7), nullable=False)
    fee_month: Mapped[str] = mapped_column(CHAR(7), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    __table_args__ = (
        CheckConstraint(
            "academic_year ~ '^[0-9]{4}-[0-9]{2}$'",
            name="ck_non_billing_months_academic_year",
        ),
        CheckConstraint(
            "fee_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'",
            name="ck_non_billing_months_fee_month",
        ),
        Index(
            "uq_non_billing_months_inst_batch_month",
            "institute_id",
            "batch_id",
            "fee_month",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )
