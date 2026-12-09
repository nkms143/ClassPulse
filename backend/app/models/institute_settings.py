"""InstituteSettings ORM model."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class InstituteSettings(Base):
    """Singleton institute profile and UPI configuration seeded from .env defaults."""

    __tablename__ = "institute_settings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    singleton_key: Mapped[str] = mapped_column(
        String(20), nullable=False, default="default", server_default=text("'default'")
    )
    institute_name: Mapped[str] = mapped_column(String(150), nullable=False)
    address: Mapped[str] = mapped_column(String(500), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    upi_id: Mapped[str] = mapped_column(String(120), nullable=False)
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
        CheckConstraint("singleton_key = 'default'", name="ck_institute_settings_singleton_key"),
        CheckConstraint(
            "LENGTH(BTRIM(institute_name)) >= 2", name="ck_institute_settings_institute_name"
        ),
        CheckConstraint("LENGTH(BTRIM(address)) >= 2", name="ck_institute_settings_address"),
        CheckConstraint("LENGTH(BTRIM(phone)) >= 7", name="ck_institute_settings_phone"),
        CheckConstraint(
            "upi_id ~ '^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+$'",
            name="ck_institute_settings_upi_id",
        ),
        Index("uq_institute_settings_singleton", "singleton_key", unique=True),
    )
