"""Index the foreign keys the operator queue and the dossier read on every poll

Postgres does not index a foreign key by itself. The panel queue
(`ConversationRepository.list_with_last_message`) takes, for every
conversation, its latest order (`orders.conversation_id` by `created_at`) and
that order's latest LabWin write (`labwin_writes.order_id` by `created_at`);
the dossier and the write retry read the same two paths. Without an index each
one is a sequential scan of the whole table.

Both composite indexes match those reads: equality on the key, newest first.

Plain CREATE INDEX: the tables are small today and the migration runs in one
transaction before deploy. It takes a SHARE lock that blocks writes to the
table while it builds; once `orders` or `labwin_writes` hold enough rows for
that to be noticeable, build such an index with CREATE INDEX CONCURRENTLY
instead (`postgresql_concurrently=True` inside
`op.get_context().autocommit_block()`, since it cannot run in a transaction).

Revision ID: e3a9c6f20b51
Revises: d1f6b3a8c492
Create Date: 2026-10-21 15:00:00.000000

"""

from typing import Sequence, Union

from alembic import op

revision: str = "e3a9c6f20b51"
down_revision: Union[str, None] = "d1f6b3a8c492"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_orders_conversation_created", "orders", ["conversation_id", "created_at"])
    op.create_index("ix_labwin_writes_order_created", "labwin_writes", ["order_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_labwin_writes_order_created", table_name="labwin_writes")
    op.drop_index("ix_orders_conversation_created", table_name="orders")
