"""case resolutions (ADR 0065)

One row each time an operator closes a handed-off case from the panel:
outcome, protocol when the order was loaded by hand, who and from which
state. Keyed by conversation because a derive from general chat leaves no
request behind.

Revision ID: e5b1c7f30a92
Revises: d7a3e9b25c14
Create Date: 2026-09-23 18:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e5b1c7f30a92"
down_revision: Union[str, None] = "d7a3e9b25c14"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "case_resolutions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("operator_id", sa.Uuid(), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("protocol", sa.String(length=32), nullable=True),
        sa.Column("from_state", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"]),
        sa.ForeignKeyConstraint(["request_id"], ["requests.id"]),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"]),
        sa.ForeignKeyConstraint(["operator_id"], ["operators.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_case_resolutions_conversation_id", "case_resolutions", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_case_resolutions_conversation_id", table_name="case_resolutions")
    op.drop_table("case_resolutions")
