"""conversations.controlled_by_operator_id: who took a conversation (ADR 0085)

Set when an operator takes control; cleared by every state change that leaves
CONTROLADO_POR_HUMANO. Conversations already taken when this runs keep a
null holder: anyone may give them back, and writing needs taking them first.

Revision ID: c9a3e5f17b42
Revises: b4e8d2c61f05
Create Date: 2026-10-19 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c9a3e5f17b42"
down_revision: Union[str, None] = "b4e8d2c61f05"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "controlled_by_operator_id",
            sa.Uuid(),
            sa.ForeignKey("operators.id", name="fk_conversations_controlled_by_operator_id"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_conversations_controlled_by_operator_id", "conversations", type_="foreignkey"
    )
    op.drop_column("conversations", "controlled_by_operator_id")
