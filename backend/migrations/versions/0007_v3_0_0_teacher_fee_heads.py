"""v3.0.0: teacher role & permissions, fee_heads, student_fee_overrides, teacher assignments, receipt fee_head_id & idempotency.

Revision ID: 0007_v3_0_0_teacher_fee_heads
Revises: 0006_v2_2_0_rollover_fee_history
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_v3_0_0_teacher_fee_heads"
down_revision: Union[str, None] = "0006_v2_2_0_rollover_fee_history"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _drop_users_role_constraints() -> None:
    """Dynamically look up and drop role / institute_id CHECK constraints on users."""
    conn = op.get_bind()
    res = conn.execute(
        sa.text(
            """
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'users'::regclass
              AND contype = 'c'
              AND (
                pg_get_constraintdef(oid) ILIKE '%role%'
                OR conname IN ('ck_users_role', 'chk_users_role_institute_id')
              )
            """
        )
    )
    rows = res.fetchall() if res is not None else [("ck_users_role",), ("chk_users_role_institute_id",)]
    for (conname,) in rows:
        op.execute(sa.text(f'ALTER TABLE users DROP CONSTRAINT IF EXISTS "{conname}";'))


def upgrade() -> None:
    # 1. users: drop role/institute_id CHECKs dynamically, add teacher flags, recreate CHECKs
    _drop_users_role_constraints()

    op.add_column(
        "users",
        sa.Column(
            "allow_multiple_classes",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "can_collect_fees",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
    )
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('super_admin', 'admin', 'operator', 'viewer', 'teacher')",
    )
    op.create_check_constraint(
        "chk_users_role_institute_id",
        "users",
        "(role = 'super_admin' AND institute_id IS NULL) OR "
        "(role IN ('admin', 'operator', 'viewer', 'teacher') AND institute_id IS NOT NULL)",
    )

    # 2. audit_logs: expand actor_role, entity_type, and action CHECKs (NOT VALID -> VALIDATE)
    op.drop_constraint("ck_audit_logs_actor_role", "audit_logs", type_="check")
    op.execute(
        """
        ALTER TABLE audit_logs
        ADD CONSTRAINT ck_audit_logs_actor_role
        CHECK (actor_role IN ('super_admin', 'admin', 'operator', 'viewer', 'teacher')) NOT VALID;
        """
    )
    op.execute("ALTER TABLE audit_logs VALIDATE CONSTRAINT ck_audit_logs_actor_role;")

    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.execute(
        """
        ALTER TABLE audit_logs
        ADD CONSTRAINT ck_audit_logs_entity_type
        CHECK (entity_type IN (
            'user', 'institute_settings', 'institute', 'batch', 'student',
            'attendance', 'fee_receipt', 'exam', 'exam_score',
            'non_billing_month', 'rollover_run',
            'fee_head', 'student_fee_override', 'teacher_class_assignment', 'teacher_fee_head_permission'
        )) NOT VALID;
        """
    )
    op.execute("ALTER TABLE audit_logs VALIDATE CONSTRAINT ck_audit_logs_entity_type;")

    op.drop_constraint("ck_audit_logs_action", "audit_logs", type_="check")
    op.execute(
        """
        ALTER TABLE audit_logs
        ADD CONSTRAINT ck_audit_logs_action
        CHECK (action IN (
            'CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID',
            'INSTITUTE_PROVISIONED', 'INSTITUTE_SELF_REGISTERED', 'INSTITUTE_ACTIVATED',
            'INSTITUTE_SUSPENDED', 'TRIAL_EXTENDED', 'PASSWORD_RESET',
            'TEACHER_FLAGS_UPDATED', 'CLASS_ASSIGNED', 'CLASS_UNASSIGNED',
            'FEE_HEAD_PERMISSION_UPDATED', 'OVERRIDE_UPSERTED',
            'INSTITUTE_TYPE_UPDATED', 'ROLLOVER_EXECUTED'
        )) NOT VALID;
        """
    )
    op.execute("ALTER TABLE audit_logs VALIDATE CONSTRAINT ck_audit_logs_action;")

    # 3. fee_heads
    op.create_table(
        "fee_heads",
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
        sa.Column("head_name", sa.String(length=100), nullable=False),
        sa.Column("default_amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column(
            "is_monthly",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("TRUE"),
        ),
        sa.Column(
            "is_system_default",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("TRUE"),
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint("LENGTH(BTRIM(head_name)) >= 2", name="ck_fee_heads_head_name"),
        sa.CheckConstraint("default_amount > 0", name="ck_fee_heads_default_amount"),
    )
    op.create_index(
        "uq_fee_heads_institute_name_normalized",
        "fee_heads",
        ["institute_id", sa.text("LOWER(REGEXP_REPLACE(BTRIM(head_name), '\\s+', ' ', 'g'))")],
        unique=True,
    )
    op.create_index(
        "uq_fee_heads_institute_system_default",
        "fee_heads",
        ["institute_id"],
        unique=True,
        postgresql_where=sa.text("is_system_default = TRUE"),
    )
    op.create_index(
        "idx_fee_heads_institute_active",
        "fee_heads",
        ["institute_id", "is_active"],
        unique=False,
    )

    # 4. student_fee_overrides
    op.create_table(
        "student_fee_overrides",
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
            "fee_head_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("fee_heads.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "is_enrolled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("TRUE"),
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint("amount > 0", name="ck_student_fee_overrides_amount"),
        sa.CheckConstraint(
            "EXTRACT(DAY FROM effective_from) = 1",
            name="ck_student_fee_overrides_effective_from",
        ),
    )
    op.create_index(
        "uq_student_fee_overrides_student_head_effective",
        "student_fee_overrides",
        ["student_id", "fee_head_id", "effective_from"],
        unique=True,
    )
    op.create_index(
        "idx_student_fee_overrides_inst_head",
        "student_fee_overrides",
        ["institute_id", "fee_head_id"],
        unique=False,
    )

    # 5. teacher_class_assignments
    op.create_table(
        "teacher_class_assignments",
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
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "batch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("batches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "is_primary",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
    )
    op.create_index(
        "uq_teacher_class_assignments_user_batch",
        "teacher_class_assignments",
        ["institute_id", "user_id", "batch_id"],
        unique=True,
    )
    op.create_index(
        "uq_teacher_class_assignments_primary",
        "teacher_class_assignments",
        ["institute_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("is_primary = TRUE"),
    )
    op.create_index(
        "idx_teacher_class_assignments_batch",
        "teacher_class_assignments",
        ["institute_id", "batch_id"],
        unique=False,
    )

    # 6. teacher_fee_head_permissions
    op.create_table(
        "teacher_fee_head_permissions",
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
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "fee_head_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("fee_heads.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
    )
    op.create_index(
        "uq_teacher_fee_head_perms_user_head",
        "teacher_fee_head_permissions",
        ["institute_id", "user_id", "fee_head_id"],
        unique=True,
    )
    op.create_index(
        "idx_teacher_fee_head_perms_head",
        "teacher_fee_head_permissions",
        ["institute_id", "fee_head_id"],
        unique=False,
    )

    # 7. Backfill system 'Tuition Fee' head for every existing institute
    op.execute(
        """
        INSERT INTO fee_heads (
            institute_id, head_name, default_amount, is_monthly,
            is_system_default, is_active, created_by, updated_by
        )
        SELECT
            i.id,
            'Tuition Fee',
            1000.00,
            TRUE,
            TRUE,
            TRUE,
            NULL,
            NULL
        FROM institutes i
        WHERE NOT EXISTS (
            SELECT 1 FROM fee_heads fh
            WHERE fh.institute_id = i.id AND fh.is_system_default = TRUE
        );
        """
    )

    # 8. fee_receipts: add nullable fee_head_id + idempotency_key, backfill, then SET NOT NULL
    op.add_column(
        "fee_receipts",
        sa.Column(
            "fee_head_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("fee_heads.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "fee_receipts",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.execute(
        """
        UPDATE fee_receipts fr
        SET fee_head_id = fh.id
        FROM fee_heads fh
        WHERE fh.institute_id = fr.institute_id
          AND fh.is_system_default = TRUE
          AND fr.fee_head_id IS NULL;
        """
    )
    op.alter_column("fee_receipts", "fee_head_id", nullable=False)
    op.create_index(
        "uq_fee_receipts_inst_idempotency",
        "fee_receipts",
        ["institute_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "idx_fee_receipts_student_head_month",
        "fee_receipts",
        ["student_id", "fee_head_id", "fee_month"],
        unique=False,
    )
    op.create_index(
        "idx_fee_receipts_created_by_created_at",
        "fee_receipts",
        ["institute_id", "created_by", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    conn = op.get_bind()
    res = conn.execute(sa.text("SELECT COUNT(*) FROM users WHERE role = 'teacher'"))
    teacher_count = res.scalar_one() if res is not None else 0
    if int(teacher_count) > 0:
        raise RuntimeError(
            "Cannot downgrade v3.0.0 migration while users with role = 'teacher' exist."
        )

    op.drop_index("idx_fee_receipts_created_by_created_at", table_name="fee_receipts")
    op.drop_index("idx_fee_receipts_student_head_month", table_name="fee_receipts")
    op.drop_index("uq_fee_receipts_inst_idempotency", table_name="fee_receipts")
    op.drop_column("fee_receipts", "idempotency_key")
    op.drop_column("fee_receipts", "fee_head_id")

    op.drop_index("idx_teacher_fee_head_perms_head", table_name="teacher_fee_head_permissions")
    op.drop_index("uq_teacher_fee_head_perms_user_head", table_name="teacher_fee_head_permissions")
    op.drop_table("teacher_fee_head_permissions")

    op.drop_index("idx_teacher_class_assignments_batch", table_name="teacher_class_assignments")
    op.drop_index("uq_teacher_class_assignments_primary", table_name="teacher_class_assignments")
    op.drop_index("uq_teacher_class_assignments_user_batch", table_name="teacher_class_assignments")
    op.drop_table("teacher_class_assignments")

    op.drop_index("idx_student_fee_overrides_inst_head", table_name="student_fee_overrides")
    op.drop_index("uq_student_fee_overrides_student_head_effective", table_name="student_fee_overrides")
    op.drop_table("student_fee_overrides")

    op.drop_index("idx_fee_heads_institute_active", table_name="fee_heads")
    op.drop_index("uq_fee_heads_institute_system_default", table_name="fee_heads")
    op.drop_index("uq_fee_heads_institute_name_normalized", table_name="fee_heads")
    op.drop_table("fee_heads")

    op.drop_constraint("ck_audit_logs_action", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_action",
        "audit_logs",
        "action IN ('CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID', "
        "'INSTITUTE_PROVISIONED', 'INSTITUTE_SELF_REGISTERED', 'INSTITUTE_ACTIVATED', 'INSTITUTE_SUSPENDED', "
        "'TRIAL_EXTENDED', 'PASSWORD_RESET')",
    )

    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_entity_type",
        "audit_logs",
        "entity_type IN ('user', 'institute_settings', 'institute', 'batch', 'student', "
        "'attendance', 'fee_receipt', 'exam', 'exam_score', 'non_billing_month', 'rollover_run')",
    )

    op.drop_constraint("ck_audit_logs_actor_role", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_actor_role",
        "audit_logs",
        "actor_role IN ('super_admin', 'admin', 'operator', 'viewer')",
    )

    _drop_users_role_constraints()
    op.drop_column("users", "can_collect_fees")
    op.drop_column("users", "allow_multiple_classes")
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
