"""Student ORM model."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Student(Base):
    """Student master records with single active batch assignment, fee override, and duplicate prevention."""

    __tablename__ = "students"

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
    student_code: Mapped[str] = mapped_column(String(30), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    parent_name: Mapped[str] = mapped_column(String(120), nullable=False)
    parent_whatsapp: Mapped[str] = mapped_column(String(10), nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("batches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    monthly_fee_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    billing_cycle_day: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    enrollment_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="Active", server_default=text("'Active'")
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
        CheckConstraint("LENGTH(BTRIM(student_code)) >= 3", name="ck_students_student_code"),
        CheckConstraint("LENGTH(BTRIM(full_name)) >= 2", name="ck_students_full_name"),
        CheckConstraint(
            "normalized_full_name = LOWER(REGEXP_REPLACE(BTRIM(full_name), '\\s+', ' ', 'g'))",
            name="ck_students_normalized_full_name",
        ),
        CheckConstraint("LENGTH(BTRIM(parent_name)) >= 2", name="ck_students_parent_name"),
        CheckConstraint("parent_whatsapp ~ '^[0-9]{10}$'", name="ck_students_parent_whatsapp"),
        CheckConstraint("monthly_fee_amount >= 0", name="ck_students_monthly_fee_amount"),
        CheckConstraint("billing_cycle_day BETWEEN 1 AND 31", name="ck_students_billing_cycle_day"),
        CheckConstraint("status IN ('Active', 'Inactive')", name="ck_students_status"),
        Index("uq_students_student_code", "student_code", unique=True),
        Index(
            "uq_students_institute_name_whatsapp",
            "institute_id",
            "normalized_full_name",
            "parent_whatsapp",
            unique=True,
        ),
        Index("idx_students_batch_status", "batch_id", "status"),
        Index("idx_students_status", "status"),
        Index("idx_students_institute_status", "institute_id", "status"),
    )
