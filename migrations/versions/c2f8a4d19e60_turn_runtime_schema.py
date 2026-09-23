"""turn runtime schema (ADR 0061)

- conversations.version: optimistic check when a turn is applied.
- messages.handled_at: which inbound messages a turn already consumed, so a
  burst becomes one turn. Existing inbound rows are backfilled as handled.
- outbox.conversation_id (backfilled from the payload) + locked_until: a real
  lease (`status = 'processing'` until `locked_until`) and a column to find a
  conversation's items without scanning JSONB.
- One pending `conversation_turn` per conversation (partial unique index).
- requests.attempts / confirmation_hash / summary_sent_at: per-field attempt
  budgets and the guard for `confirm_order`.

Revision ID: c2f8a4d19e60
Revises: b1e5d0c7a2f3
Create Date: 2026-09-23 11:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c2f8a4d19e60"
down_revision: Union[str, None] = "b1e5d0c7a2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
    )

    op.add_column("messages", sa.Column("handled_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE messages SET handled_at = created_at WHERE direction = 'in'")
    op.create_index(
        "ix_messages_unhandled_inbound",
        "messages",
        ["conversation_id", "created_at"],
        postgresql_where=sa.text("direction = 'in' AND handled_at IS NULL"),
    )

    op.add_column(
        "outbox",
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id")),
    )
    op.add_column("outbox", sa.Column("locked_until", sa.DateTime(timezone=True)))
    op.execute(
        """
        UPDATE outbox o
           SET conversation_id = c.id
          FROM conversations c
         WHERE c.id::text = o.payload->>'conversation_id'
        """
    )
    op.create_index("ix_outbox_conversation_id", "outbox", ["conversation_id"])
    op.create_index(
        "ux_outbox_one_pending_turn",
        "outbox",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("type = 'conversation_turn' AND status = 'pending'"),
    )

    op.add_column(
        "requests",
        sa.Column(
            "attempts",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("requests", sa.Column("confirmation_hash", sa.String(64)))
    op.add_column("requests", sa.Column("summary_sent_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("requests", "summary_sent_at")
    op.drop_column("requests", "confirmation_hash")
    op.drop_column("requests", "attempts")
    op.drop_index("ux_outbox_one_pending_turn", table_name="outbox")
    op.drop_index("ix_outbox_conversation_id", table_name="outbox")
    op.drop_column("outbox", "locked_until")
    op.drop_column("outbox", "conversation_id")
    op.drop_index("ix_messages_unhandled_inbound", table_name="messages")
    op.drop_column("messages", "handled_at")
    op.drop_column("conversations", "version")
