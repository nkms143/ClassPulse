"""User ORM model."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class User(Base):
    """Institute staff, tutors, admins, and read-only auditors."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    institute_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutes.id", ondelete="RESTRICT"),
        nullable=True,
    )
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    allow_multiple_classes: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    can_collect_fees: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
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
        CheckConstraint("LENGTH(BTRIM(full_name)) >= 2", name="ck_users_full_name"),
        CheckConstraint(
            "email = LOWER(BTRIM(email)) AND LENGTH(email) >= 5", name="ck_users_email"
        ),
        CheckConstraint(
            "role IN ('super_admin', 'admin', 'operator', 'viewer', 'teacher')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "(role = 'super_admin' AND institute_id IS NULL) OR "
            "(role IN ('admin', 'operator', 'viewer', 'teacher') AND institute_id IS NOT NULL)",
            name="chk_users_role_institute_id",
        ),
        CheckConstraint("token_version >= 1", name="ck_users_token_version"),
        CheckConstraint(
            "(role = 'teacher') OR (allow_multiple_classes = FALSE AND can_collect_fees = FALSE)",
            name="chk_users_teacher_flags",
        ),
        Index("uq_users_email_lower", text("LOWER(email)"), unique=True),
        Index("idx_users_role_active", "role", "is_active"),
        Index("idx_users_institute_role_active", "institute_id", "role", "is_active"),
    )
