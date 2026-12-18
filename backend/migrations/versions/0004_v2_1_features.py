"""v2.1.0 features: fee discounts, student date_of_birth, audit_logs exam entities, exams & exam_scores tables.

Revision ID: 0004_v2_1_features
Revises: 0003_password_reset_otp
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_v2_1_features"
down_revision: Union[str, None] = "0003_password_reset_otp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. fee_receipts: discount_amount + discount_reason + check constraint
    op.add_column(
        "fee_receipts",
        sa.Column(
            "discount_amount",
            sa.Numeric(precision=10, scale=2),
            nullable=False,
            server_default=sa.text("0.00"),
        ),
    )
    op.add_column(
        "fee_receipts",
        sa.Column("discount_reason", sa.String(length=255), nullable=True),
    )
    op.create_check_constraint(
        "ck_fee_receipts_discount_amount",
        "fee_receipts",
        "discount_amount >= 0 AND (amount_paid + discount_amount) <= amount_due",
    )

    # 2. students: date_of_birth
    op.add_column(
        "students",
        sa.Column("date_of_birth", sa.Date(), nullable=True),
    )

    # 3. audit_logs: expand ck_audit_logs_entity_type to include 'exam' and 'exam_score'
    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_entity_type",
        "audit_logs",
        "entity_type IN ('user', 'institute_settings', 'institute', 'batch', 'student', "
        "'attendance', 'fee_receipt', 'exam', 'exam_score')",
    )

    # 4. exams table
    op.create_table(
        "exams",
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
            nullable=False,
        ),
        sa.Column("exam_name", sa.String(length=150), nullable=False),
        sa.Column("exam_date", sa.Date(), nullable=False),
        sa.Column("max_marks", sa.Numeric(precision=7, scale=2), nullable=False),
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
        sa.CheckConstraint("LENGTH(BTRIM(exam_name)) >= 2", name="ck_exams_exam_name"),
        sa.CheckConstraint("max_marks > 0", name="ck_exams_max_marks"),
    )
    op.create_index("idx_exams_institute_date", "exams", ["institute_id", "exam_date"], unique=False)
    op.create_index("idx_exams_batch_date", "exams", ["batch_id", "exam_date"], unique=False)

    # 5. exam_scores table
    op.create_table(
        "exam_scores",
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
            "exam_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("exams.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("students.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "marks_obtained",
            sa.Numeric(precision=7, scale=2),
            nullable=False,
            server_default=sa.text("0.00"),
        ),
        sa.Column(
            "is_absent",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
        sa.Column("remarks", sa.String(length=255), nullable=True),
        sa.Column(
            "alert_sent",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
        sa.Column("alert_sent_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("marks_obtained >= 0", name="ck_exam_scores_marks_obtained"),
    )
    op.create_index(
        "uq_exam_scores_exam_student", "exam_scores", ["exam_id", "student_id"], unique=True
    )
    op.create_index(
        "idx_exam_scores_institute_exam", "exam_scores", ["institute_id", "exam_id"], unique=False
    )
    op.create_index("idx_exam_scores_student", "exam_scores", ["student_id"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_exam_scores_student", table_name="exam_scores")
    op.drop_index("idx_exam_scores_institute_exam", table_name="exam_scores")
    op.drop_index("uq_exam_scores_exam_student", table_name="exam_scores")
    op.drop_table("exam_scores")

    op.drop_index("idx_exams_batch_date", table_name="exams")
    op.drop_index("idx_exams_institute_date", table_name="exams")
    op.drop_table("exams")

    op.drop_constraint("ck_audit_logs_entity_type", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_entity_type",
        "audit_logs",
        "entity_type IN ('user', 'institute_settings', 'institute', 'batch', 'student', 'attendance', 'fee_receipt')",
    )

    op.drop_column("students", "date_of_birth")

    op.drop_constraint("ck_fee_receipts_discount_amount", "fee_receipts", type_="check")
    op.drop_column("fee_receipts", "discount_reason")
    op.drop_column("fee_receipts", "discount_amount")
