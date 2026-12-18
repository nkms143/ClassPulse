"""v2.1.0 polish: add message_logs table for unified broadcast/birthday message tracking.

Revision ID: 0005_v2_1_polish
Revises: 0004_v2_1_features
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_v2_1_polish"
down_revision: Union[str, None] = "0004_v2_1_features"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "message_logs",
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
        sa.Column("message_type", sa.String(length=30), nullable=False),
        sa.Column("context_key", sa.String(length=64), nullable=False),
        sa.Column(
            "sent_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "sent_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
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
        "uq_message_logs_inst_student_type_ctx",
        "message_logs",
        ["institute_id", "student_id", "message_type", "context_key"],
        unique=True,
    )
    op.create_index(
        "idx_message_logs_inst_type_ctx",
        "message_logs",
        ["institute_id", "message_type", "context_key"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_message_logs_inst_type_ctx", table_name="message_logs")
    op.drop_index("uq_message_logs_inst_student_type_ctx", table_name="message_logs")
    op.drop_table("message_logs")
