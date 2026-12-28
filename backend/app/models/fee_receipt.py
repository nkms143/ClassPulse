"""FeeReceipt ORM model."""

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
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FeeReceipt(Base):
    """Immutable confirmed monthly fee receipts (Paid/Partial) with admin-only voiding."""

    __tablename__ = "fee_receipts"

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
    receipt_no: Mapped[str] = mapped_column(String(40), nullable=False)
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
    fee_head_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("fee_heads.id", ondelete="RESTRICT"),
        nullable=False,
    )
    fee_month: Mapped[str] = mapped_column(String(7), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_group_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    amount_due: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    amount_paid: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    discount_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False)
    transaction_ref_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    pdf_storage_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    voided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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
            "fee_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="ck_fee_receipts_fee_month"
        ),
        CheckConstraint("amount_due > 0", name="ck_fee_receipts_amount_due"),
        CheckConstraint(
            "amount_paid > 0 AND amount_paid <= amount_due", name="ck_fee_receipts_amount_paid"
        ),
        CheckConstraint(
            "discount_amount >= 0 AND (amount_paid + discount_amount) <= amount_due",
            name="ck_fee_receipts_discount_amount",
        ),
        CheckConstraint(
            "payment_mode IN ('UPI', 'Cash', 'Bank Transfer')",
            name="ck_fee_receipts_payment_mode",
        ),
        CheckConstraint(
            "status IN ('Paid', 'Partial', 'Voided')", name="ck_fee_receipts_status"
        ),
        CheckConstraint(
            "(status = 'Voided' AND void_reason IS NOT NULL AND LENGTH(BTRIM(void_reason)) > 0 "
            "AND voided_by IS NOT NULL AND voided_at IS NOT NULL) "
            "OR (status IN ('Paid', 'Partial') AND void_reason IS NULL "
            "AND voided_by IS NULL AND voided_at IS NULL)",
            name="chk_fee_receipts_void_consistency",
        ),
        Index("uq_fee_receipts_receipt_no", "receipt_no", unique=True),
        Index("idx_fee_receipts_student_month", "student_id", "fee_month"),
        Index("idx_fee_receipts_month_status", "fee_month", "status"),
        Index("idx_fee_receipts_payment_date", "payment_date"),
        Index(
            "idx_fee_receipts_institute_month_status",
            "institute_id",
            "fee_month",
            "status",
        ),
        Index(
            "uq_fee_receipts_inst_idempotency",
            "institute_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "idx_fee_receipts_student_head_month",
            "student_id",
            "fee_head_id",
            "fee_month",
        ),
        Index(
            "idx_fee_receipts_created_by_created_at",
            "institute_id",
            "created_by",
            "created_at",
        ),
        Index(
            "idx_fee_receipts_inst_payment_group",
            "institute_id",
            "payment_group_key",
            postgresql_where=text("payment_group_key IS NOT NULL"),
        ),
    )
