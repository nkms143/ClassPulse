"""Institute ORM model (evolved from institute_settings for multi-tenancy)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Institute(Base):
    """Multi-tenant institute profile, UPI configuration, and SaaS subscription/trial state."""

    __tablename__ = "institutes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    institute_name: Mapped[str] = mapped_column(String(150), nullable=False)
    address: Mapped[str] = mapped_column(String(500), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    upi_id: Mapped[str] = mapped_column(String(120), nullable=False)
    plan_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="Trial", server_default=text("'Trial'")
    )
    trial_ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    institute_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="tuition", server_default=text("'tuition'")
    )
    features: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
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
        CheckConstraint(
            "LENGTH(BTRIM(institute_name)) >= 2", name="ck_institutes_institute_name"
        ),
        CheckConstraint("LENGTH(BTRIM(address)) >= 2", name="ck_institutes_address"),
        CheckConstraint("LENGTH(BTRIM(phone)) >= 7", name="ck_institutes_phone"),
        CheckConstraint(
            "upi_id ~ '^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+$'",
            name="ck_institutes_upi_id",
        ),
        CheckConstraint(
            "plan_status IN ('Trial', 'Active', 'Suspended')",
            name="ck_institutes_plan_status",
        ),
        CheckConstraint(
            "institute_type IN ('tuition', 'school')",
            name="ck_institutes_institute_type",
        ),
        Index("idx_institutes_plan_status_active", "plan_status", "is_active"),
        Index("idx_institutes_created_at", "created_at"),
    )
