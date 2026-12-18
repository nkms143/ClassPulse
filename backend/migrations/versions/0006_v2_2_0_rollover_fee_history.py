"""v2.2.0: academic year rollover, effective-dated student_fee_history, non_billing_months, institute_type/features.

Revision ID: 0006_v2_2_0_rollover_fee_history
Revises: 0005_v2_1_polish
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_v2_2_0_rollover_fee_history"
down_revision: Union[str, None] = "0005_v2_1_polish"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 0. Required extension for daterange exclusion constraint
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")

    # 1. institutes: institute_type + features
    op.add_column(
        "institutes",
        sa.Column(
            "institute_type",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'tuition'"),
        ),
    )
    op.add_column(
        "institutes",
        sa.Column(
            "features",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_check_constraint(
        "ck_institutes_institute_type",
        "institutes",
        "institute_type IN ('tuition', 'school')",
    )

    # 2. batches: academic_year, start_date, end_date, dates check, backfill, new unique index
    op.add_column(
        "batches",
        sa.Column("academic_year", sa.String(length=7), nullable=True),
    )
    op.add_column(
        "batches",
        sa.Column("start_date", sa.Date(), nullable=True),
    )
    op.add_column(
        "batches",
        sa.Column("end_date", sa.Date(), nullable=True),
    )
    op.create_check_constraint(
        "ck_batches_academic_year",
        "batches",
        "academic_year IS NULL OR academic_year ~ '^[0-9]{4}-[0-9]{2}$'",
    )
    op.create_check_constraint(
        "batches_dates_ck",
        "batches",
        "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
    )
    op.execute("UPDATE batches SET academic_year = '2026-27' WHERE academic_year IS NULL;")
    op.create_index(
        "uq_batches_institute_name_year_normalized",
        "batches",
        [
            "institute_id",
            sa.text("LOWER(REGEXP_REPLACE(BTRIM(batch_name), '\\s+', ' ', 'g'))"),
            "academic_year",
        ],
        unique=True,
    )
    op.drop_index("uq_batches_institute_name_normalized", table_name="batches")

    # 3. student_fee_history
    op.create_table(
        "student_fee_history",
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
            "batch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("batches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("monthly_fee_amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column(
            "created_by",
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
        sa.CheckConstraint("monthly_fee_amount > 0", name="ck_student_fee_history_monthly_fee"),
        sa.CheckConstraint(
            "EXTRACT(DAY FROM effective_from) = 1",
            name="ck_student_fee_history_effective_from",
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR (effective_to >= effective_from "
            "AND effective_to = (DATE_TRUNC('month', effective_to) + INTERVAL '1 month - 1 day')::date)",
            name="ck_student_fee_history_effective_to",
        ),
    )
    op.execute(
        "ALTER TABLE student_fee_history "
        "ADD CONSTRAINT student_fee_history_no_overlap "
        "EXCLUDE USING gist (student_id WITH =, daterange(effective_from, effective_to, '[]') WITH &&);"
    )
    op.create_index(
        "uq_student_fee_history_open",
        "student_fee_history",
        ["student_id"],
        unique=True,
        postgresql_where=sa.text("effective_to IS NULL"),
    )
    op.create_index(
        "ix_student_fee_history_lookup",
        "student_fee_history",
        ["institute_id", "student_id", "effective_from"],
        unique=False,
    )
    op.execute(
        """
        INSERT INTO student_fee_history (
            institute_id, student_id, batch_id, monthly_fee_amount,
            effective_from, effective_to, reason, created_by
        )
        SELECT
            institute_id,
            id,
            batch_id,
            monthly_fee_amount,
            DATE_TRUNC('month', enrollment_date)::date,
            NULL,
            'Initial backfill v2.2.0',
            created_by
        FROM students
        WHERE NOT EXISTS (
            SELECT 1 FROM student_fee_history sfh WHERE sfh.student_id = students.id
        );
        """
    )

    # 4. non_billing_months
    op.create_table(
        "non_billing_months",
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
            "batch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("batches.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("academic_year", sa.String(length=7), nullable=False),
        sa.Column("fee_month", sa.CHAR(length=7), nullable=False),
        sa.Column(
            "created_by",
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
        sa.CheckConstraint(
            "academic_year ~ '^[0-9]{4}-[0-9]{2}$'",
            name="ck_non_billing_months_academic_year",
        ),
        sa.CheckConstraint(
            "fee_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'",
            name="ck_non_billing_months_fee_month",
        ),
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_non_billing_months_inst_batch_month "
        "ON non_billing_months (institute_id, batch_id, fee_month) NULLS NOT DISTINCT;"
    )

    # 5. rollover_runs
    op.create_table(
        "rollover_runs",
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
        sa.Column("from_academic_year", sa.String(length=7), nullable=False),
        sa.Column("to_academic_year", sa.String(length=7), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "options",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_by",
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
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('preview', 'running', 'completed', 'failed')",
            name="ck_rollover_runs_status",
        ),
    )
    op.create_index(
        "uq_rollover_runs_inst_idempotency",
        "rollover_runs",
        ["institute_id", "idempotency_key"],
        unique=True,
    )

    # 6. student_promotions
    op.create_table(
        "student_promotions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("rollover_runs.id", ondelete="RESTRICT"),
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
            "from_batch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("batches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "to_batch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("batches.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("from_fee", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("to_fee", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "action IN ('promote', 'retain', 'graduate', 'dropout')",
            name="ck_student_promotions_action",
        ),
        sa.CheckConstraint("from_fee > 0", name="ck_student_promotions_from_fee"),
        sa.CheckConstraint("to_fee IS NULL OR to_fee > 0", name="ck_student_promotions_to_fee"),
    )
    op.create_index("idx_student_promotions_run", "student_promotions", ["run_id"], unique=False)
    op.create_index(
        "idx_student_promotions_inst_student",
        "student_promotions",
        ["institute_id", "student_id"],
        unique=False,
    )

    # 7. audit_logs: expand ck_audit_logs_entity_type using NOT VALID then VALIDATE CONSTRAINT
    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.execute(
        """
        ALTER TABLE audit_logs
        ADD CONSTRAINT ck_audit_logs_entity_type
        CHECK (entity_type IN (
            'user', 'institute_settings', 'institute', 'batch', 'student',
            'attendance', 'fee_receipt', 'exam', 'exam_score',
            'non_billing_month', 'rollover_run'
        )) NOT VALID;
        """
    )
    op.execute("ALTER TABLE audit_logs VALIDATE CONSTRAINT ck_audit_logs_entity_type;")


def downgrade() -> None:
    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_entity_type",
        "audit_logs",
        "entity_type IN ('user', 'institute_settings', 'institute', 'batch', 'student', "
        "'attendance', 'fee_receipt', 'exam', 'exam_score')",
    )

    op.drop_index("idx_student_promotions_inst_student", table_name="student_promotions")
    op.drop_index("idx_student_promotions_run", table_name="student_promotions")
    op.drop_table("student_promotions")

    op.drop_index("uq_rollover_runs_inst_idempotency", table_name="rollover_runs")
    op.drop_table("rollover_runs")

    op.drop_index("uq_non_billing_months_inst_batch_month", table_name="non_billing_months")
    op.drop_table("non_billing_months")

    op.drop_index("ix_student_fee_history_lookup", table_name="student_fee_history")
    op.drop_index("uq_student_fee_history_open", table_name="student_fee_history")
    op.drop_constraint("student_fee_history_no_overlap", "student_fee_history", type_="exclude")
    op.drop_table("student_fee_history")

    op.create_index(
        "uq_batches_institute_name_normalized",
        "batches",
        [
            "institute_id",
            sa.text("LOWER(REGEXP_REPLACE(BTRIM(batch_name), '\\s+', ' ', 'g'))"),
        ],
        unique=True,
    )
    op.drop_index("uq_batches_institute_name_year_normalized", table_name="batches")
    op.drop_constraint("batches_dates_ck", "batches", type_="check")
    op.drop_constraint("ck_batches_academic_year", "batches", type_="check")
    op.drop_column("batches", "end_date")
    op.drop_column("batches", "start_date")
    op.drop_column("batches", "academic_year")

    op.drop_constraint("ck_institutes_institute_type", "institutes", type_="check")
    op.drop_column("institutes", "features")
    op.drop_column("institutes", "institute_type")
