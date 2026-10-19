"""messages.operator_id: who wrote a human message (ADR 0085)

Carried from the panel through the outbox payload and stored when the worker
logs the sent message. Null for inbound, the agent's replies and human
messages written before this.

Revision ID: d2f6b8a4c913
Revises: c9a3e5f17b42
Create Date: 2026-10-19 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d2f6b8a4c913"
down_revision: Union[str, None] = "c9a3e5f17b42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column(
            "operator_id",
            sa.Uuid(),
            sa.ForeignKey("operators.id", name="fk_messages_operator_id"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_constraint("fk_messages_operator_id", "messages", type_="foreignkey")
    op.drop_column("messages", "operator_id")
