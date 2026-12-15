"""RegistrationOtp ORM model for Flow B self-service institute email verification."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RegistrationOtp(Base):
    """Single-purpose email OTP verification table for Flow B self-service registration."""

    __tablename__ = "registration_otps"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    purpose: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="register_institute",
        server_default=text("'register_institute'"),
    )
    otp_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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
            "email = LOWER(BTRIM(email)) AND LENGTH(email) >= 5",
            name="ck_registration_otps_email",
        ),
        CheckConstraint(
            "purpose IN ('register_institute', 'password_reset')",
            name="ck_registration_otps_purpose",
        ),
        CheckConstraint(
            "attempt_count >= 0 AND attempt_count <= 5",
            name="ck_registration_otps_attempt_count",
        ),
        Index("idx_registration_otps_email_created", "email", "created_at"),
        Index("idx_registration_otps_email_purpose_created", "email", "purpose", "created_at"),
        Index("idx_registration_otps_expires_at", "expires_at"),
    )
