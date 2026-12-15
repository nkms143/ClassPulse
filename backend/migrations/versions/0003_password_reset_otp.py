"""Add purpose column and composite index to registration_otps for password reset OTPs.

Revision ID: 0003_password_reset_otp
Revises: 0002_multitenant_v2
Create Date: 2026-12-15
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_password_reset_otp"
down_revision: Union[str, None] = "0002_multitenant_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "registration_otps",
        sa.Column(
            "purpose",
            sa.String(length=30),
            nullable=False,
            server_default=sa.text("'register_institute'"),
        ),
    )
    op.create_check_constraint(
        "ck_registration_otps_purpose",
        "registration_otps",
        "purpose IN ('register_institute', 'password_reset')",
    )
    op.create_index(
        "idx_registration_otps_email_purpose_created",
        "registration_otps",
        ["email", "purpose", "created_at"],
        unique=False,
    )

    op.drop_constraint("ck_audit_logs_action", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_action",
        "audit_logs",
        "action IN ('CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID', "
        "'INSTITUTE_PROVISIONED', 'INSTITUTE_SELF_REGISTERED', 'INSTITUTE_ACTIVATED', 'INSTITUTE_SUSPENDED', "
        "'TRIAL_EXTENDED', 'PASSWORD_RESET')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_audit_logs_action", "audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_logs_action",
        "audit_logs",
        "action IN ('CREATE', 'UPDATE', 'DEACTIVATE', 'REACTIVATE', 'BULK_UPSERT', 'ALERT_SENT', 'VOID', "
        "'INSTITUTE_PROVISIONED', 'INSTITUTE_SELF_REGISTERED', 'INSTITUTE_ACTIVATED', 'INSTITUTE_SUSPENDED', "
        "'TRIAL_EXTENDED')",
    )

    op.drop_index("idx_registration_otps_email_purpose_created", table_name="registration_otps")
    op.drop_constraint("ck_registration_otps_purpose", "registration_otps", type_="check")
    op.drop_column("registration_otps", "purpose")
