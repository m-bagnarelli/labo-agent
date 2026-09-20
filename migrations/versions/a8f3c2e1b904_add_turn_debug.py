"""turn_debug table for operator Haiku/Jev prompts (ADR 0038)

Langfuse keeps traces; the operator dossier cannot query it. One row per
inbound text turn holds the redacted Haiku and Jev prompt/response so staging
shows them after a WhatsApp message. Jev is fire-and-forget, so the row is
inserted pending and updated when the shadow call finishes.

Revision ID: a8f3c2e1b904
Revises: d4b2e81c9a70
Create Date: 2026-09-20 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a8f3c2e1b904"
down_revision: Union[str, Sequence[str], None] = "d4b2e81c9a70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "turn_debug",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("inbound_message_id", sa.Uuid(), nullable=False),
        sa.Column("patient_text", sa.Text(), nullable=True),
        sa.Column("haiku", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("jev", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"]),
        sa.ForeignKeyConstraint(["inbound_message_id"], ["messages.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("inbound_message_id"),
    )
    op.create_index(
        "ix_turn_debug_conversation_created",
        "turn_debug",
        ["conversation_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_turn_debug_conversation_created", table_name="turn_debug")
    op.drop_table("turn_debug")
