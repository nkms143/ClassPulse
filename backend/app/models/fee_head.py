"""FeeHead ORM model for institute-scoped configurable fee heads."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FeeHead(Base):
    """Institute-scoped fee head; system 'Tuition Fee' head has is_system_default=True."""

    __tablename__ = "fee_heads"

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
    head_name: Mapped[str] = mapped_column(String(100), nullable=False)
    default_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    is_monthly: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    is_system_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    __table_args__ = (
        CheckConstraint("LENGTH(BTRIM(head_name)) >= 2", name="ck_fee_heads_head_name"),
        CheckConstraint(
            "((is_system_default = TRUE AND default_amount >= 0) "
            "OR (is_system_default = FALSE AND default_amount > 0))",
            name="ck_fee_heads_default_amount",
        ),
        Index(
            "uq_fee_heads_institute_name_normalized",
            "institute_id",
            text("LOWER(REGEXP_REPLACE(BTRIM(head_name), '\\s+', ' ', 'g'))"),
            unique=True,
        ),
        Index(
            "uq_fee_heads_institute_system_default",
            "institute_id",
            unique=True,
            postgresql_where=text("is_system_default = TRUE"),
        ),
        Index("idx_fee_heads_institute_active", "institute_id", "is_active"),
    )
