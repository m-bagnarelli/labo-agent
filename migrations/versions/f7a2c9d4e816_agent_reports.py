"""agent reports (ADR 0086)

One row each time an operator reports something the agent got wrong: the
optional note, a snapshot of the conversation at the click, and the Slack
message once posted. Only conversation, tenant and operator are foreign keys,
so the report survives `/reset`.

Revision ID: f7a2c9d4e816
Revises: d2f6b8a4c913
Create Date: 2026-10-18 23:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f7a2c9d4e816"
down_revision: Union[str, None] = "d2f6b8a4c913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("operator_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("slack_ts", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"]),
        sa.ForeignKeyConstraint(["operator_id"], ["operators.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_reports_tenant_created", "agent_reports", ["tenant_id", "created_at"])
    op.create_index("ix_agent_reports_conversation_id", "agent_reports", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_reports_conversation_id", table_name="agent_reports")
    op.drop_index("ix_agent_reports_tenant_created", table_name="agent_reports")
    op.drop_table("agent_reports")
