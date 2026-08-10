"""add conversations.state_changed_at

The operator queue sorts by how long a conversation has been waiting. The only
timestamp available so far was updated_at, which every inbound message bumps —
a patient who keeps writing "hola?" while waiting would look freshly arrived
and sink to the bottom of the queue. This column moves only on FSM transitions.

Existing rows get updated_at as their best available approximation.

Revision ID: 7c3e9d5a2f10
Revises: 45f2c9a1b8d4
Create Date: 2026-08-10 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '7c3e9d5a2f10'
down_revision: Union[str, Sequence[str], None] = '45f2c9a1b8d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'conversations',
        sa.Column(
            'state_changed_at',
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    # Best approximation for rows that predate the column.
    op.execute("UPDATE conversations SET state_changed_at = updated_at")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('conversations', 'state_changed_at')
