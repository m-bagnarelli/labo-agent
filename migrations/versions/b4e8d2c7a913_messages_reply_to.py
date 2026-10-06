"""messages.reply_to_wa_id (ADR 0078)

The WhatsApp message a tap answered: a «Sí, confirmo» tapped on an earlier
summary must not confirm the current one.

Revision ID: b4e8d2c7a913
Revises: e5c1a7b30d94
Create Date: 2026-10-06 18:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b4e8d2c7a913"
down_revision: Union[str, None] = "e5c1a7b30d94"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("reply_to_wa_id", sa.String(length=128), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "reply_to_wa_id")
