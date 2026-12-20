"""v3.1.0 contract hardening: student_promotions >= 0, fee_heads default_amount, users teacher flags CHECK.

Revision ID: 0010_v3_1_0_contract_hardening
Revises: 0009_allow_zero_fee_history
Create Date: 2026-12-20
"""

import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

logger = logging.getLogger("alembic.runtime.migration")

revision: str = "0010_v3_1_0_contract_hardening"
down_revision: Union[str, None] = "0009_allow_zero_fee_history"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _drop_student_promotions_fee_constraints() -> None:
    """Dynamically look up and drop from_fee / to_fee CHECK constraints on student_promotions."""
    conn = op.get_bind()
    res = conn.execute(
        sa.text(
            """
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'student_promotions'::regclass
              AND contype = 'c'
              AND (
                pg_get_constraintdef(oid) ILIKE '%from_fee%'
                OR pg_get_constraintdef(oid) ILIKE '%to_fee%'
                OR conname IN ('ck_student_promotions_from_fee', 'ck_student_promotions_to_fee')
              )
            """
        )
    )
    rows = (
        res.fetchall()
        if res is not None
        else [("ck_student_promotions_from_fee",), ("ck_student_promotions_to_fee",)]
    )
    for (conname,) in rows:
        op.execute(sa.text(f'ALTER TABLE student_promotions DROP CONSTRAINT IF EXISTS "{conname}";'))


def upgrade() -> None:
    # 1. student_promotions: allow from_fee >= 0 and to_fee IS NULL OR to_fee >= 0
    _drop_student_promotions_fee_constraints()
    op.create_check_constraint(
        "ck_student_promotions_from_fee",
        "student_promotions",
        "from_fee >= 0",
    )
    op.create_check_constraint(
        "ck_student_promotions_to_fee",
        "student_promotions",
        "to_fee IS NULL OR to_fee >= 0",
    )

    # 2. fee_heads: allow default_amount >= 0 only for system Tuition Fee head
    op.execute(
        sa.text('ALTER TABLE fee_heads DROP CONSTRAINT IF EXISTS "ck_fee_heads_default_amount";')
    )
    op.create_check_constraint(
        "ck_fee_heads_default_amount",
        "fee_heads",
        "((is_system_default = TRUE AND default_amount >= 0) OR (is_system_default = FALSE AND default_amount > 0))",
    )

    # 3. users: pre-clean non-teacher flags, log exact rowcount, and add chk_users_teacher_flags
    conn = op.get_bind()
    clean_res = conn.execute(
        sa.text(
            """
            UPDATE users
            SET allow_multiple_classes = FALSE,
                can_collect_fees = FALSE
            WHERE role != 'teacher'
              AND (allow_multiple_classes = TRUE OR can_collect_fees = TRUE)
            """
        )
    )
    cleaned_rows = clean_res.rowcount if clean_res is not None else 0
    logger.info(
        "0010_v3_1_0_contract_hardening: reset non-teacher flags on %s user row(s).",
        cleaned_rows,
    )
    op.create_check_constraint(
        "chk_users_teacher_flags",
        "users",
        "(role = 'teacher') OR (allow_multiple_classes = FALSE AND can_collect_fees = FALSE)",
    )


def downgrade() -> None:
    op.drop_constraint("chk_users_teacher_flags", "users", type_="check")

    op.drop_constraint("ck_fee_heads_default_amount", "fee_heads", type_="check")
    op.create_check_constraint(
        "ck_fee_heads_default_amount",
        "fee_heads",
        "default_amount > 0",
    )

    op.drop_constraint("ck_student_promotions_to_fee", "student_promotions", type_="check")
    op.drop_constraint("ck_student_promotions_from_fee", "student_promotions", type_="check")
    op.create_check_constraint(
        "ck_student_promotions_from_fee",
        "student_promotions",
        "from_fee > 0",
    )
    op.create_check_constraint(
        "ck_student_promotions_to_fee",
        "student_promotions",
        "to_fee IS NULL OR to_fee > 0",
    )
