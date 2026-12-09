"""Initial PostgreSQL schema for ClassPulse matching 02_system_contract.yaml.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
    op.execute("CREATE SEQUENCE IF NOT EXISTS student_code_seq START WITH 1 INCREMENT BY 1;")
    op.execute("CREATE SEQUENCE IF NOT EXISTS attendance_code_seq START WITH 1 INCREMENT BY 1;")
    op.execute("CREATE SEQUENCE IF NOT EXISTS receipt_no_seq START WITH 1 INCREMENT BY 1;")

    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("token_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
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
        sa.CheckConstraint("LENGTH(BTRIM(full_name)) >= 2", name="ck_users_full_name"),
        sa.CheckConstraint(
            "email = LOWER(BTRIM(email)) AND LENGTH(email) >= 5", name="ck_users_email"
        ),
        sa.CheckConstraint("role IN ('admin', 'operator', 'viewer')", name="ck_users_role"),
        sa.CheckConstraint("token_version >= 1", name="ck_users_token_version"),
    )
    op.create_index("uq_users_email_lower", "users", [sa.text("LOWER(email)")], unique=True)
    op.create_index("idx_users_role_active", "users", ["role", "is_active"], unique=False)

    op.create_table(
        "institute_settings",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "singleton_key",
            sa.String(length=20),
            server_default=sa.text("'default'"),
            nullable=False,
        ),
        sa.Column("institute_name", sa.String(length=150), nullable=False),
        sa.Column("address", sa.String(length=500), nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("upi_id", sa.String(length=120), nullable=False),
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
        sa.CheckConstraint("singleton_key = 'default'", name="ck_institute_settings_singleton_key"),
        sa.CheckConstraint(
            "LENGTH(BTRIM(institute_name)) >= 2", name="ck_institute_settings_institute_name"
        ),
        sa.CheckConstraint("LENGTH(BTRIM(address)) >= 2", name="ck_institute_settings_address"),
        sa.CheckConstraint("LENGTH(BTRIM(phone)) >= 7", name="ck_institute_settings_phone"),
        sa.CheckConstraint(
            "upi_id ~ '^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+$'",
            name="ck_institute_settings_upi_id",
        ),
    )
    op.create_index(
        "uq_institute_settings_singleton", "institute_settings", ["singleton_key"], unique=True
    )

    op.create_table(
        "batches",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("batch_name", sa.String(length=120), nullable=False),
        sa.Column("schedule_description", sa.String(length=255), nullable=True),
        sa.Column("default_monthly_fee", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("token_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=False),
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
        sa.CheckConstraint("LENGTH(BTRIM(batch_name)) >= 2", name="ck_batches_batch_name"),
        sa.CheckConstraint("default_monthly_fee > 0", name="ck_batches_default_monthly_fee"),
    )
    op.create_index(
        "uq_batches_name_normalized",
        "batches",
        [sa.text("LOWER(REGEXP_REPLACE(BTRIM(batch_name), '\\s+', ' ', 'g'))")],
        unique=True,
    )
    op.create_index("idx_batches_is_active", "batches", ["is_active"], unique=False)

    op.create_table(
        "students",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("student_code", sa.String(length=30), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("normalized_full_name", sa.String(length=120), nullable=False),
        sa.Column("parent_name", sa.String(length=120), nullable=False),
        sa.Column("parent_whatsapp", sa.String(length=10), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("monthly_fee_amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("billing_cycle_day", sa.SmallInteger(), nullable=False),
        sa.Column("enrollment_date", sa.Date(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'Active'"), nullable=False
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=False),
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
        sa.ForeignKeyConstraint(["batch_id"], ["batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("LENGTH(BTRIM(student_code)) >= 3", name="ck_students_student_code"),
        sa.CheckConstraint("LENGTH(BTRIM(full_name)) >= 2", name="ck_students_full_name"),
        sa.CheckConstraint(
            "normalized_full_name = LOWER(REGEXP_REPLACE(BTRIM(full_name), '\\s+', ' ', 'g'))",
            name="ck_students_normalized_full_name",
        ),
        sa.CheckConstraint("LENGTH(BTRIM(parent_name)) >= 2", name="ck_students_parent_name"),
        sa.CheckConstraint("parent_whatsapp ~ '^[0-9]{10}$'", name="ck_students_parent_whatsapp"),
        sa.CheckConstraint("monthly_fee_amount > 0", name="ck_students_monthly_fee_amount"),
        sa.CheckConstraint("billing_cycle_day BETWEEN 1 AND 31", name="ck_students_billing_cycle_day"),
        sa.CheckConstraint("status IN ('Active', 'Inactive')", name="ck_students_status"),
    )
    op.create_index("uq_students_student_code", "students", ["student_code"], unique=True)
    op.create_index(
        "uq_students_normalized_name_whatsapp",
        "students",
        ["normalized_full_name", "parent_whatsapp"],
        unique=True,
    )
    op.create_index("idx_students_batch_status", "students", ["batch_id", "status"], unique=False)
    op.create_index("idx_students_status", "students", ["status"], unique=False)

    op.create_table(
        "attendance",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("attendance_code", sa.String(length=30), nullable=False),
        sa.Column("attendance_date", sa.Date(), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("marked_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("alert_sent", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.Column("alert_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=False),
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
        sa.ForeignKeyConstraint(["batch_id"], ["batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["student_id"], ["students.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["marked_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("status IN ('Present', 'Absent', 'Late')", name="ck_attendance_status"),
    )
    op.create_index(
        "uq_attendance_student_date",
        "attendance",
        ["student_id", "attendance_date"],
        unique=True,
    )
    op.create_index("uq_attendance_code", "attendance", ["attendance_code"], unique=True)
    op.create_index(
        "idx_attendance_date_batch", "attendance", ["attendance_date", "batch_id"], unique=False
    )
    op.create_index(
        "idx_attendance_status_date", "attendance", ["status", "attendance_date"], unique=False
    )

    op.create_table(
        "fee_receipts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("receipt_no", sa.String(length=40), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fee_month", sa.String(length=7), nullable=False),
        sa.Column("amount_due", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("amount_paid", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("payment_mode", sa.String(length=20), nullable=False),
        sa.Column("transaction_ref_no", sa.String(length=100), nullable=True),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("remarks", sa.String(length=500), nullable=True),
        sa.Column("pdf_storage_key", sa.String(length=255), nullable=True),
        sa.Column("void_reason", sa.String(length=500), nullable=True),
        sa.Column("voided_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=False),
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
        sa.ForeignKeyConstraint(["student_id"], ["students.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["voided_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "fee_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="ck_fee_receipts_fee_month"
        ),
        sa.CheckConstraint("amount_due > 0", name="ck_fee_receipts_amount_due"),
        sa.CheckConstraint(
            "amount_paid > 0 AND amount_paid <= amount_due", name="ck_fee_receipts_amount_paid"
        ),
        sa.CheckConstraint(
            "payment_mode IN ('UPI', 'Cash', 'Bank Transfer')",
            name="ck_fee_receipts_payment_mode",
        ),
        sa.CheckConstraint(
            "status IN ('Paid', 'Partial', 'Voided')", name="ck_fee_receipts_status"
        ),
        sa.CheckConstraint(
            "(status = 'Voided' AND void_reason IS NOT NULL AND LENGTH(BTRIM(void_reason)) > 0 "
            "AND voided_by IS NOT NULL AND voided_at IS NOT NULL) "
            "OR (status IN ('Paid', 'Partial') AND void_reason IS NULL "
            "AND voided_by IS NULL AND voided_at IS NULL)",
            name="chk_fee_receipts_void_consistency",
        ),
    )
    op.create_index("uq_fee_receipts_receipt_no", "fee_receipts", ["receipt_no"], unique=True)
    op.create_index(
        "idx_fee_receipts_student_month", "fee_receipts", ["student_id", "fee_month"], unique=False
    )
    op.create_index(
        "idx_fee_receipts_month_status", "fee_receipts", ["fee_month", "status"], unique=False
    )
    op.create_index("idx_fee_receipts_payment_date", "fee_receipts", ["payment_date"], unique=False)

    op.create_table(
        "audit_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_role", sa.String(length=20), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=False),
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
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "actor_role IN ('admin', 'operator', 'viewer')", name="ck_audit_logs_actor_role"
        ),
        sa.CheckConstraint(
            "entity_type IN ('user', 'institute_settings', 'batch', 'student', 'attendance', 'fee_receipt')",
            name="ck_audit_logs_entity_type",
        ),
        sa.CheckConstraint(
            "action IN ('CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID')",
            name="ck_audit_logs_action",
        ),
    )
    op.create_index("idx_audit_logs_entity", "audit_logs", ["entity_type", "entity_id"], unique=False)
    op.create_index(
        "idx_audit_logs_actor_created", "audit_logs", ["actor_user_id", "created_at"], unique=False
    )
    op.create_index("idx_audit_logs_created_at", "audit_logs", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("fee_receipts")
    op.drop_table("attendance")
    op.drop_table("students")
    op.drop_table("batches")
    op.drop_table("institute_settings")
    op.drop_table("users")
    op.execute("DROP SEQUENCE IF EXISTS receipt_no_seq;")
    op.execute("DROP SEQUENCE IF EXISTS attendance_code_seq;")
    op.execute("DROP SEQUENCE IF EXISTS student_code_seq;")
