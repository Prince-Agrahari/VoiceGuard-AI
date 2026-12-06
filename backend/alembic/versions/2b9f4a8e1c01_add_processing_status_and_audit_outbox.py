"""add processing status and audit outbox

Revision ID: 2b9f4a8e1c01
Revises: 130e2d05b63e
Create Date: 2026-12-06 03:48:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "2b9f4a8e1c01"
down_revision: Union[str, Sequence[str], None] = "130e2d05b63e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: add 'processing' to calls.status and create audit_outbox."""
    with op.batch_alter_table("calls", schema=None) as batch_op:
        batch_op.drop_constraint("ck_calls_status", type_="check")
        batch_op.create_check_constraint(
            "ck_calls_status",
            "status IN ('pending', 'processing', 'audited', 'failed')",
        )

    op.create_table(
        "audit_outbox",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("call_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("task_id", sa.String(length=128), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'dispatched', 'completed', 'failed')",
            name="ck_audit_outbox_status",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="ck_audit_outbox_attempts_nonneg",
        ),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("audit_outbox", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_audit_outbox_call_id"), ["call_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_audit_outbox_status"), ["status"], unique=False
        )
        batch_op.create_index(
            "ix_audit_outbox_status_created", ["status", "created_at"], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("audit_outbox", schema=None) as batch_op:
        batch_op.drop_index("ix_audit_outbox_status_created")
        batch_op.drop_index(batch_op.f("ix_audit_outbox_status"))
        batch_op.drop_index(batch_op.f("ix_audit_outbox_call_id"))

    op.drop_table("audit_outbox")

    with op.batch_alter_table("calls", schema=None) as batch_op:
        batch_op.drop_constraint("ck_calls_status", type_="check")
        batch_op.create_check_constraint(
            "ck_calls_status",
            "status IN ('pending', 'audited', 'failed')",
        )
