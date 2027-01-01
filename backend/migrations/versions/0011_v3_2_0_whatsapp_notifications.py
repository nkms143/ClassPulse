"""v3.2.0 WhatsApp notifications: notification_logs, students consent columns, fee_receipts payment_group_key, audit_logs expansion.

Revision ID: 0011_v3_2_0_whatsapp
Revises: 0010_v3_1_0_contract_hardening
Create Date: 2026-12-28
"""

import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0011_v3_2_0_whatsapp"
down_revision: Union[str, None] = "0010_v3_1_0_contract_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_ENTITY_TYPES = ("notification",)
NEW_ACTIONS = ("NOTIFICATION_SEND", "NOTIFICATION_OPTOUT", "WHATSAPP_CONSENT_UPDATE")

BASE_ENTITY_TYPES = (
    "user",
    "institute_settings",
    "institute",
    "batch",
    "student",
    "attendance",
    "fee_receipt",
    "exam",
    "exam_score",
    "non_billing_month",
    "rollover_run",
    "fee_head",
    "student_fee_override",
    "teacher_class_assignment",
    "teacher_fee_head_permission",
)

BASE_ACTIONS = (
    "CREATE",
    "UPDATE",
    "DEACTIVATE",
    "REACTIVATE",
    "BULK_UPSERT",
    "ALERT_SENT",
    "VOID",
    "INSTITUTE_PROVISIONED",
    "INSTITUTE_SELF_REGISTERED",
    "INSTITUTE_ACTIVATED",
    "INSTITUTE_SUSPENDED",
    "TRIAL_EXTENDED",
    "PASSWORD_RESET",
    "TEACHER_FLAGS_UPDATED",
    "CLASS_ASSIGNED",
    "CLASS_UNASSIGNED",
    "FEE_HEAD_PERMISSION_UPDATED",
    "OVERRIDE_UPSERTED",
    "INSTITUTE_TYPE_UPDATED",
    "ROLLOVER_EXECUTED",
)


def _extract_quoted_values(constraint_def: str) -> list[str]:
    """Extract single-quoted enum literals from a PostgreSQL CHECK constraint definition."""
    return re.findall(r"'([^']+)'", constraint_def)


def _expand_audit_check(
    constraint_name: str,
    column_name: str,
    fallback_values: tuple[str, ...],
    add_values: tuple[str, ...],
) -> None:
    """Dynamically read existing pg_constraint definition and recreate it with unioned values."""
    conn = op.get_bind()
    existing_values: list[str] = []
    drop_names: list[str] = []

    res = conn.execute(
        sa.text(
            """
            SELECT conname, pg_get_constraintdef(oid)
            FROM pg_constraint
            WHERE conrelid = 'audit_logs'::regclass
              AND contype = 'c'
              AND (conname = :conname OR pg_get_constraintdef(oid) ILIKE :colpattern)
            """
        ),
        {"conname": constraint_name, "colpattern": f"%{column_name}%"},
    )
    rows = res.fetchall() if res is not None else []
    for conname, condef in rows:
        drop_names.append(conname)
        if condef:
            for val in _extract_quoted_values(condef):
                if val not in existing_values:
                    existing_values.append(val)

    if not existing_values:
        existing_values = list(fallback_values)

    merged: list[str] = list(existing_values)
    for val in add_values:
        if val not in merged:
            merged.append(val)

    for conname in drop_names:
        op.execute(sa.text(f'ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS "{conname}";'))
    if not drop_names:
        op.execute(sa.text(f'ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS "{constraint_name}";'))

    literals = ", ".join(f"'{v}'" for v in merged)
    op.create_check_constraint(
        constraint_name,
        "audit_logs",
        f"{column_name} IN ({literals})",
    )


def upgrade() -> None:
    # 1. Create notification_logs table (text-only, ZERO token/link columns, ZERO raw phone numbers)
    op.create_table(
        "notification_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "institute_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("institutes.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("students.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "attendance_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("attendance.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "exam_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("exams.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "receipt_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("fee_receipts.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("payment_group_key", sa.String(length=100), nullable=True),
        sa.Column("receipt_ids_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("channel", sa.String(length=20), nullable=False, server_default=sa.text("'whatsapp'")),
        sa.Column("provider", sa.String(length=20), nullable=False, server_default=sa.text("'msg91'")),
        sa.Column("template_type", sa.String(length=40), nullable=False),
        sa.Column("template_name", sa.String(length=100), nullable=False),
        sa.Column("context_key", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("source_score_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_result_text", sa.String(length=40), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("provider_message_id", sa.String(length=160), nullable=True),
        sa.Column("recipient_last4", sa.CHAR(length=4), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("attempt_no", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_provider_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.CheckConstraint("channel IN ('whatsapp')", name="ck_notification_logs_channel"),
        sa.CheckConstraint("provider IN ('msg91')", name="ck_notification_logs_provider"),
        sa.CheckConstraint(
            "template_type IN ('absent_inform', 'marks_secured', 'fee_receipt')",
            name="ck_notification_logs_template_type",
        ),
        sa.CheckConstraint("version >= 1", name="ck_notification_logs_version"),
        sa.CheckConstraint(
            "recipient_last4 ~ '^[0-9]{4}$'",
            name="ck_notification_logs_recipient_last4",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'sent', 'delivered', 'read', 'failed')",
            name="ck_notification_logs_status",
        ),
        sa.CheckConstraint("attempt_no >= 1", name="ck_notification_logs_attempt_no"),
    )

    op.create_index(
        "uq_notification_logs_inst_idem",
        "notification_logs",
        ["institute_id", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "uq_notification_logs_active_dedupe",
        "notification_logs",
        ["institute_id", "student_id", "template_type", "context_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'sent', 'delivered', 'read')"),
    )
    op.create_index(
        "uq_notification_logs_provider_msg_id",
        "notification_logs",
        ["provider", "provider_message_id"],
        unique=True,
        postgresql_where=sa.text("provider_message_id IS NOT NULL"),
    )
    op.create_index(
        "idx_notification_logs_inst_student_created",
        "notification_logs",
        ["institute_id", "student_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_notification_logs_exam",
        "notification_logs",
        ["exam_id"],
        unique=False,
        postgresql_where=sa.text("exam_id IS NOT NULL"),
    )
    op.create_index(
        "idx_notification_logs_attendance",
        "notification_logs",
        ["attendance_id"],
        unique=False,
        postgresql_where=sa.text("attendance_id IS NOT NULL"),
    )
    op.create_index(
        "idx_notification_logs_payment_group",
        "notification_logs",
        ["payment_group_key"],
        unique=False,
        postgresql_where=sa.text("payment_group_key IS NOT NULL"),
    )

    # 2. Add 7 WhatsApp consent columns + 5 CHECK constraints to students
    op.add_column(
        "students",
        sa.Column("whatsapp_opt_in", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
    )
    op.add_column(
        "students",
        sa.Column("whatsapp_opt_in_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "students",
        sa.Column(
            "whatsapp_opt_in_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "students",
        sa.Column("whatsapp_opt_in_source", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "students",
        sa.Column("whatsapp_opt_in_note", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "students",
        sa.Column("whatsapp_opt_out_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "students",
        sa.Column("whatsapp_opt_out_reason", sa.String(length=30), nullable=True),
    )

    op.create_check_constraint(
        "chk_students_whatsapp_opt_in_source",
        "students",
        "whatsapp_opt_in_source IS NULL OR whatsapp_opt_in_source IN ('admission_form', 'paper_form', 'whatsapp_reply', 'verbal_office')",
    )
    op.create_check_constraint(
        "chk_students_whatsapp_opt_out_reason",
        "students",
        "whatsapp_opt_out_reason IS NULL OR whatsapp_opt_out_reason IN ('MANUAL_OPTOUT', 'PROVIDER_OPTOUT', 'NUMBER_CHANGED')",
    )
    op.create_check_constraint(
        "chk_students_whatsapp_verbal_note",
        "students",
        "NOT (whatsapp_opt_in = TRUE AND whatsapp_opt_in_source = 'verbal_office' AND LENGTH(BTRIM(COALESCE(whatsapp_opt_in_note, ''))) = 0)",
    )
    op.create_check_constraint(
        "chk_students_whatsapp_opt_out_pair",
        "students",
        "(whatsapp_opt_out_at IS NULL) = (whatsapp_opt_out_reason IS NULL)",
    )
    op.create_check_constraint(
        "chk_students_whatsapp_opt_in_state",
        "students",
        "whatsapp_opt_in = FALSE OR (whatsapp_opt_in_at IS NOT NULL AND whatsapp_opt_in_source IS NOT NULL AND whatsapp_opt_out_at IS NULL AND whatsapp_opt_out_reason IS NULL)",
    )

    # 3. Add nullable payment_group_key (no backfill) + partial index on fee_receipts
    op.add_column(
        "fee_receipts",
        sa.Column("payment_group_key", sa.String(length=100), nullable=True),
    )
    op.create_index(
        "idx_fee_receipts_inst_payment_group",
        "fee_receipts",
        ["institute_id", "payment_group_key"],
        unique=False,
        postgresql_where=sa.text("payment_group_key IS NOT NULL"),
    )

    # 4. Expand audit_logs CHECK constraints dynamically via pg_constraint union
    _expand_audit_check(
        "ck_audit_logs_entity_type",
        "entity_type",
        BASE_ENTITY_TYPES,
        NEW_ENTITY_TYPES,
    )
    _expand_audit_check(
        "ck_audit_logs_action",
        "action",
        BASE_ACTIONS,
        NEW_ACTIONS,
    )


def downgrade() -> None:
    conn = op.get_bind()

    notif_count = conn.execute(sa.text("SELECT COUNT(*) FROM notification_logs")).scalar() or 0
    if notif_count > 0:
        raise RuntimeError(
            f"Cannot downgrade 0011_v3_2_0_whatsapp_notifications: {notif_count} row(s) exist in notification_logs."
        )

    pg_count = (
        conn.execute(
            sa.text("SELECT COUNT(*) FROM fee_receipts WHERE payment_group_key IS NOT NULL")
        ).scalar()
        or 0
    )
    if pg_count > 0:
        raise RuntimeError(
            f"Cannot downgrade 0011_v3_2_0_whatsapp_notifications: {pg_count} row(s) in fee_receipts have payment_group_key set."
        )

    audit_count = (
        conn.execute(
            sa.text(
                """
                SELECT COUNT(*) FROM audit_logs
                WHERE entity_type = 'notification'
                   OR action IN ('NOTIFICATION_SEND', 'NOTIFICATION_OPTOUT', 'WHATSAPP_CONSENT_UPDATE')
                """
            )
        ).scalar()
        or 0
    )
    if audit_count > 0:
        raise RuntimeError(
            f"Cannot downgrade 0011_v3_2_0_whatsapp_notifications: {audit_count} v3.2.0 audit_logs row(s) exist."
        )

    consent_count = (
        conn.execute(
            sa.text(
                """
                SELECT COUNT(*) FROM students
                WHERE whatsapp_opt_in = TRUE
                   OR whatsapp_opt_in_at IS NOT NULL
                   OR whatsapp_opt_in_by IS NOT NULL
                   OR whatsapp_opt_in_source IS NOT NULL
                   OR whatsapp_opt_in_note IS NOT NULL
                   OR whatsapp_opt_out_at IS NOT NULL
                   OR whatsapp_opt_out_reason IN ('MANUAL_OPTOUT', 'PROVIDER_OPTOUT', 'NUMBER_CHANGED')
                   OR whatsapp_opt_out_reason IS NOT NULL
                """
            )
        ).scalar()
        or 0
    )
    if consent_count > 0:
        raise RuntimeError(
            f"Cannot downgrade 0011_v3_2_0_whatsapp_notifications: {consent_count} student row(s) contain WhatsApp consent/opt-out data."
        )

    # Restore audit_logs CHECK constraints (removing v3.2.0 values)
    op.execute(sa.text('ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS "ck_audit_logs_action";'))
    base_actions_sql = ", ".join(f"'{v}'" for v in BASE_ACTIONS)
    op.create_check_constraint(
        "ck_audit_logs_action",
        "audit_logs",
        f"action IN ({base_actions_sql})",
    )

    op.execute(
        sa.text('ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS "ck_audit_logs_entity_type";')
    )
    base_entities_sql = ", ".join(f"'{v}'" for v in BASE_ENTITY_TYPES)
    op.create_check_constraint(
        "ck_audit_logs_entity_type",
        "audit_logs",
        f"entity_type IN ({base_entities_sql})",
    )

    # Drop fee_receipts.payment_group_key
    op.drop_index("idx_fee_receipts_inst_payment_group", table_name="fee_receipts")
    op.drop_column("fee_receipts", "payment_group_key")

    # Drop students CHECK constraints and columns
    op.drop_constraint("chk_students_whatsapp_opt_in_state", "students", type_="check")
    op.drop_constraint("chk_students_whatsapp_opt_out_pair", "students", type_="check")
    op.drop_constraint("chk_students_whatsapp_verbal_note", "students", type_="check")
    op.drop_constraint("chk_students_whatsapp_opt_out_reason", "students", type_="check")
    op.drop_constraint("chk_students_whatsapp_opt_in_source", "students", type_="check")

    op.drop_column("students", "whatsapp_opt_out_reason")
    op.drop_column("students", "whatsapp_opt_out_at")
    op.drop_column("students", "whatsapp_opt_in_note")
    op.drop_column("students", "whatsapp_opt_in_source")
    op.drop_column("students", "whatsapp_opt_in_by")
    op.drop_column("students", "whatsapp_opt_in_at")
    op.drop_column("students", "whatsapp_opt_in")

    # Drop notification_logs indexes and table
    op.drop_index("idx_notification_logs_payment_group", table_name="notification_logs")
    op.drop_index("idx_notification_logs_attendance", table_name="notification_logs")
    op.drop_index("idx_notification_logs_exam", table_name="notification_logs")
    op.drop_index("idx_notification_logs_inst_student_created", table_name="notification_logs")
    op.drop_index("uq_notification_logs_provider_msg_id", table_name="notification_logs")
    op.drop_index("uq_notification_logs_active_dedupe", table_name="notification_logs")
    op.drop_index("uq_notification_logs_inst_idem", table_name="notification_logs")
    op.drop_table("notification_logs")
