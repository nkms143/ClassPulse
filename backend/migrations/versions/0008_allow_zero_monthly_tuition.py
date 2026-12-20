"""Allow 0.00 for monthly tuition (batches.default_monthly_fee & students.monthly_fee_amount).

Revision ID: 0008_allow_zero_monthly_tuition
Revises: 0007_v3_0_0_teacher_fee_heads
Create Date: 2026-12-19
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0008_allow_zero_monthly_tuition"
down_revision: Union[str, None] = "0007_v3_0_0_teacher_fee_heads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_batches_default_monthly_fee", "batches", type_="check")
    op.create_check_constraint(
        "ck_batches_default_monthly_fee",
        "batches",
        "default_monthly_fee >= 0",
    )

    op.drop_constraint("ck_students_monthly_fee_amount", "students", type_="check")
    op.create_check_constraint(
        "ck_students_monthly_fee_amount",
        "students",
        "monthly_fee_amount >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_students_monthly_fee_amount", "students", type_="check")
    op.create_check_constraint(
        "ck_students_monthly_fee_amount",
        "students",
        "monthly_fee_amount > 0",
    )

    op.drop_constraint("ck_batches_default_monthly_fee", "batches", type_="check")
    op.create_check_constraint(
        "ck_batches_default_monthly_fee",
        "batches",
        "default_monthly_fee > 0",
    )
