"""add messages.source

Identifies who wrote each outbound message — "agent" or "human" — so the
operator panel can render the agent's replies apart from the operator's.
Inbound messages keep it NULL (direction already says "in"). Existing
outbound rows predate operators writing at all, so they are all agent work.

Revision ID: 45f2c9a1b8d4
Revises: 231bacd0a443
Create Date: 2026-08-08 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '45f2c9a1b8d4'
down_revision: Union[str, Sequence[str], None] = '231bacd0a443'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('messages', sa.Column('source', sa.String(length=16), nullable=True))
    # All outbound rows that predate this change were written by the agent.
    op.execute("UPDATE messages SET source = 'agent' WHERE direction = 'out'")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('messages', 'source')
