"""Batch ORM model."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Batch(Base):
    """Tuition batches/classes with default monthly fee used to auto-fill student enrollment."""

    __tablename__ = "batches"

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
    batch_name: Mapped[str] = mapped_column(String(120), nullable=False)
    schedule_description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    default_monthly_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    academic_year: Mapped[str | None] = mapped_column(String(7), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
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
        CheckConstraint("LENGTH(BTRIM(batch_name)) >= 2", name="ck_batches_batch_name"),
        CheckConstraint("default_monthly_fee >= 0", name="ck_batches_default_monthly_fee"),
        CheckConstraint(
            "academic_year IS NULL OR academic_year ~ '^[0-9]{4}-[0-9]{2}$'",
            name="ck_batches_academic_year",
        ),
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="batches_dates_ck",
        ),
        Index(
            "uq_batches_institute_name_year_normalized",
            "institute_id",
            text("LOWER(REGEXP_REPLACE(BTRIM(batch_name), '\\s+', ' ', 'g'))"),
            "academic_year",
            unique=True,
        ),
        Index("idx_batches_is_active", "is_active"),
        Index("idx_batches_institute_active", "institute_id", "is_active"),
    )
