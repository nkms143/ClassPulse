"""Evolve schema to v2.0.0 multi-tenant architecture.

Revision ID: 0002_multitenant_v2
Revises: 0001_initial_schema
Create Date: 2026-12-11
"""

import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.core.security import hash_password

revision: str = "0002_multitenant_v2"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Evolve institute_settings -> institutes
    op.drop_index("uq_institute_settings_singleton", table_name="institute_settings")
    op.drop_constraint(
        "ck_institute_settings_singleton_key", "institute_settings", type_="check"
    )
    op.rename_table("institute_settings", "institutes")
    op.drop_column("institutes", "singleton_key")

    op.add_column(
        "institutes",
        sa.Column(
            "plan_status",
            sa.String(length=20),
            server_default=sa.text("'Trial'"),
            nullable=False,
        ),
    )
    op.add_column(
        "institutes",
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "institutes",
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("TRUE"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_institutes_plan_status",
        "institutes",
        "plan_status IN ('Trial', 'Active', 'Suspended')",
    )
    op.create_index(
        "idx_institutes_plan_status_active",
        "institutes",
        ["plan_status", "is_active"],
        unique=False,
    )
    op.create_index(
        "idx_institutes_created_at",
        "institutes",
        ["created_at"],
        unique=False,
    )

    # Mark any existing migrated institute row as Active so existing v1.0.x tenants remain accessible
    op.execute("UPDATE institutes SET plan_status = 'Active', is_active = TRUE;")

    # Ensure a default institute exists if tenant tables already have data
    op.execute(
        """
        INSERT INTO institutes (institute_name, address, phone, upi_id, plan_status, is_active)
        SELECT 'ClassPulse Tuition Institute', 'Main Road, City', '+91-9876543210', 'classpulse@upi', 'Active', TRUE
        WHERE NOT EXISTS (SELECT 1 FROM institutes)
          AND (
              EXISTS (SELECT 1 FROM users)
              OR EXISTS (SELECT 1 FROM batches)
              OR EXISTS (SELECT 1 FROM students)
          );
        """
    )

    # 2. Add institute_id to users, batches, students, attendance, fee_receipts, audit_logs
    for table_name in (
        "users",
        "batches",
        "students",
        "attendance",
        "fee_receipts",
        "audit_logs",
    ):
        op.add_column(
            table_name,
            sa.Column("institute_id", postgresql.UUID(as_uuid=True), nullable=True),
        )

    # Backfill existing rows with the first institute
    op.execute(
        """
        UPDATE users
        SET institute_id = (SELECT id FROM institutes ORDER BY created_at ASC LIMIT 1)
        WHERE institute_id IS NULL AND role IN ('admin', 'operator', 'viewer');
        """
    )
    for table_name in ("batches", "students", "attendance", "fee_receipts", "audit_logs"):
        op.execute(
            f"""
            UPDATE {table_name}
            SET institute_id = (SELECT id FROM institutes ORDER BY created_at ASC LIMIT 1)
            WHERE institute_id IS NULL;
            """
        )

    # Enforce NOT NULL on tenant-owned tables (users.institute_id stays nullable for super_admin)
    for table_name in ("batches", "students", "attendance", "fee_receipts", "audit_logs"):
        op.alter_column(table_name, "institute_id", nullable=False)

    # Add Foreign Keys ON DELETE RESTRICT
    for table_name in (
        "users",
        "batches",
        "students",
        "attendance",
        "fee_receipts",
        "audit_logs",
    ):
        op.create_foreign_key(
            f"fk_{table_name}_institute_id_institutes",
            table_name,
            "institutes",
            ["institute_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    # 3. Update users constraints & indexes
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('super_admin', 'admin', 'operator', 'viewer')",
    )
    op.create_check_constraint(
        "chk_users_role_institute_id",
        "users",
        "(role = 'super_admin' AND institute_id IS NULL) OR "
        "(role IN ('admin', 'operator', 'viewer') AND institute_id IS NOT NULL)",
    )
    op.create_index(
        "idx_users_institute_role_active",
        "users",
        ["institute_id", "role", "is_active"],
        unique=False,
    )

    # 4. Update batches composite unique index
    op.drop_index("uq_batches_name_normalized", table_name="batches")
    op.create_index(
        "uq_batches_institute_name_normalized",
        "batches",
        ["institute_id", sa.text("LOWER(REGEXP_REPLACE(BTRIM(batch_name), '\\s+', ' ', 'g'))")],
        unique=True,
    )
    op.create_index(
        "idx_batches_institute_active",
        "batches",
        ["institute_id", "is_active"],
        unique=False,
    )

    # 5. Update students composite unique index
    op.drop_index("uq_students_normalized_name_whatsapp", table_name="students")
    op.create_index(
        "uq_students_institute_name_whatsapp",
        "students",
        ["institute_id", "normalized_full_name", "parent_whatsapp"],
        unique=True,
    )
    op.create_index(
        "idx_students_institute_status",
        "students",
        ["institute_id", "status"],
        unique=False,
    )

    # 6. Update attendance & fee_receipts indexes
    op.create_index(
        "idx_attendance_institute_date_batch",
        "attendance",
        ["institute_id", "attendance_date", "batch_id"],
        unique=False,
    )
    op.create_index(
        "idx_fee_receipts_institute_month_status",
        "fee_receipts",
        ["institute_id", "fee_month", "status"],
        unique=False,
    )

    # 7. Update audit_logs constraints & indexes
    op.drop_constraint("ck_audit_logs_actor_role", "audit_logs", type_="check")
    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.drop_constraint("ck_audit_logs_action", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_actor_role",
        "audit_logs",
        "actor_role IN ('super_admin', 'admin', 'operator', 'viewer')",
    )
    op.create_check_constraint(
        "ck_audit_logs_entity_type",
        "audit_logs",
        "entity_type IN ('user', 'institute_settings', 'institute', 'batch', 'student', 'attendance', 'fee_receipt')",
    )
    op.create_check_constraint(
        "ck_audit_logs_action",
        "audit_logs",
        "action IN ('CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID', "
        "'INSTITUTE_PROVISIONED', 'INSTITUTE_SELF_REGISTERED', 'INSTITUTE_ACTIVATED', 'INSTITUTE_SUSPENDED', 'TRIAL_EXTENDED')",
    )
    op.create_index(
        "idx_audit_logs_institute_created",
        "audit_logs",
        ["institute_id", "created_at"],
        unique=False,
    )

    # 8. Create registration_otps table
    op.create_table(
        "registration_otps",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("otp_hash", sa.String(length=255), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "email = LOWER(BTRIM(email)) AND LENGTH(email) >= 5",
            name="ck_registration_otps_email",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND attempt_count <= 5",
            name="ck_registration_otps_attempt_count",
        ),
    )
    op.create_index(
        "idx_registration_otps_email_created",
        "registration_otps",
        ["email", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_registration_otps_expires_at",
        "registration_otps",
        ["expires_at"],
        unique=False,
    )

    # 9. Seed super_admin from SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD if configured
    super_email = (os.getenv("SUPER_ADMIN_EMAIL") or "").strip().lower()
    super_password = os.getenv("SUPER_ADMIN_PASSWORD") or ""
    super_name = (os.getenv("SUPER_ADMIN_NAME") or "Platform Super Admin").strip()
    if super_email and super_password:
        pw_hash = hash_password(super_password)
        conn = op.get_bind()
        conn.execute(
            sa.text(
                """
                INSERT INTO users (full_name, email, password_hash, role, institute_id, is_active, token_version)
                SELECT :full_name, :email, :password_hash, 'super_admin', NULL, TRUE, 1
                WHERE NOT EXISTS (
                    SELECT 1 FROM users WHERE LOWER(email) = :email
                );
                """
            ),
            {
                "full_name": super_name,
                "email": super_email,
                "password_hash": pw_hash,
            },
        )


def downgrade() -> None:
    op.drop_index("idx_registration_otps_expires_at", table_name="registration_otps")
    op.drop_index("idx_registration_otps_email_created", table_name="registration_otps")
    op.drop_table("registration_otps")

    op.drop_index("idx_audit_logs_institute_created", table_name="audit_logs")
    op.drop_constraint("ck_audit_logs_action", "audit_logs", type_="check")
    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.drop_constraint("ck_audit_logs_actor_role", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_actor_role",
        "audit_logs",
        "actor_role IN ('admin', 'operator', 'viewer')",
    )
    op.create_check_constraint(
        "ck_audit_logs_entity_type",
        "audit_logs",
        "entity_type IN ('user', 'institute_settings', 'batch', 'student', 'attendance', 'fee_receipt')",
    )
    op.create_check_constraint(
        "ck_audit_logs_action",
        "audit_logs",
        "action IN ('CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID')",
    )

    op.drop_index("idx_fee_receipts_institute_month_status", table_name="fee_receipts")
    op.drop_index("idx_attendance_institute_date_batch", table_name="attendance")

    op.drop_index("idx_students_institute_status", table_name="students")
    op.drop_index("uq_students_institute_name_whatsapp", table_name="students")
    op.create_index(
        "uq_students_normalized_name_whatsapp",
        "students",
        ["normalized_full_name", "parent_whatsapp"],
        unique=True,
    )

    op.drop_index("idx_batches_institute_active", table_name="batches")
    op.drop_index("uq_batches_institute_name_normalized", table_name="batches")
    op.create_index(
        "uq_batches_name_normalized",
        "batches",
        [sa.text("LOWER(REGEXP_REPLACE(BTRIM(batch_name), '\\s+', ' ', 'g'))")],
        unique=True,
    )

    op.drop_index("idx_users_institute_role_active", table_name="users")
    op.drop_constraint("chk_users_role_institute_id", "users", type_="check")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.execute("DELETE FROM users WHERE role = 'super_admin';")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('admin', 'operator', 'viewer')",
    )

    for table_name in (
        "audit_logs",
        "fee_receipts",
        "attendance",
        "students",
        "batches",
        "users",
    ):
        op.drop_constraint(
            f"fk_{table_name}_institute_id_institutes", table_name, type_="foreignkey"
        )
        op.drop_column(table_name, "institute_id")

    op.drop_index("idx_institutes_created_at", table_name="institutes")
    op.drop_index("idx_institutes_plan_status_active", table_name="institutes")
    op.drop_constraint("ck_institutes_plan_status", "institutes", type_="check")
    op.drop_column("institutes", "is_active")
    op.drop_column("institutes", "trial_ends_at")
    op.drop_column("institutes", "plan_status")

    op.add_column(
        "institutes",
        sa.Column(
            "singleton_key",
            sa.String(length=20),
            server_default=sa.text("'default'"),
            nullable=False,
        ),
    )
    op.rename_table("institutes", "institute_settings")
    op.create_check_constraint(
        "ck_institute_settings_singleton_key",
        "institute_settings",
        "singleton_key = 'default'",
    )
    op.create_index(
        "uq_institute_settings_singleton",
        "institute_settings",
        ["singleton_key"],
        unique=True,
    )
