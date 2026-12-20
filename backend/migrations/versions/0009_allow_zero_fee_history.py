"""Allow 0.00 for student_fee_history.monthly_fee_amount in school mode.

Revision ID: 0009_allow_zero_fee_history
Revises: 0008_allow_zero_monthly_tuition
Create Date: 2026-12-19
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0009_allow_zero_fee_history"
down_revision: Union[str, None] = "0008_allow_zero_monthly_tuition"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_student_fee_history_monthly_fee", "student_fee_history", type_="check"
    )
    op.create_check_constraint(
        "ck_student_fee_history_monthly_fee",
        "student_fee_history",
        "monthly_fee_amount >= 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_student_fee_history_monthly_fee", "student_fee_history", type_="check"
    )
    op.create_check_constraint(
        "ck_student_fee_history_monthly_fee",
        "student_fee_history",
        "monthly_fee_amount > 0",
    )
