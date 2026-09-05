"""add orders.wa_message_id

Identifies the inbound message that originated an order. UNIQUE so the durable
outbox pipeline (F3.1) can re-run extraction after a process death without
duplicating orders: the extraction outcome commits atomically with the order
row, and a retry reuses the existing row instead of inserting a second one
(AGENTS.md principle 5 idempotency at the frontiers). NULL is allowed — Postgres
unique constraints tolerate any number of NULLs, and only photo-derived orders
carry a message id.

Revision ID: 6fdad03adc80
Revises: 45f2c9a1b8d4
Create Date: 2026-08-10 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '6fdad03adc80'
down_revision: Union[str, Sequence[str], None] = '7c3e9d5a2f10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('orders', sa.Column('wa_message_id', sa.String(length=128), nullable=True))
    op.create_unique_constraint('uq_orders_wa_message_id', 'orders', ['wa_message_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('uq_orders_wa_message_id', 'orders', type_='unique')
    op.drop_column('orders', 'wa_message_id')
