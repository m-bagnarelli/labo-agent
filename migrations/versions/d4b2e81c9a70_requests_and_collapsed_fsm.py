"""requests table and collapsed conversation FSM (ADR 0034)

The durable object of a study intake is now a `requests` row. Conversation
state shrinks to the request status plus the human and reserved payment
states. Wizard names (ESPERANDO_ORDEN, ELIGIENDO_SEDE, …) are mapped away.

In-flight staging chats are not reconstructed slot-by-slot: `/reset` is the
supported recovery (documented in the ADR). Open conversations still get a
request row so the dossier is not empty after deploy.

Revision ID: d4b2e81c9a70
Revises: c3e8a91f4b70
Create Date: 2026-09-20 01:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d4b2e81c9a70"
down_revision: Union[str, Sequence[str], None] = "c3e8a91f4b70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_STATE_MAP = """
UPDATE conversations
   SET state = CASE state
         WHEN 'CONSULTA_GENERAL' THEN 'INICIO'
         WHEN 'ESPERANDO_ORDEN' THEN 'COLLECTING'
         WHEN 'VERIFICANDO_COBERTURA' THEN 'COLLECTING'
         WHEN 'ELIGIENDO_SEDE' THEN 'COLLECTING'
         WHEN 'PIDIENDO_DATOS' THEN 'COLLECTING'
         WHEN 'CORRIGIENDO_DATOS' THEN 'COLLECTING'
         WHEN 'EXTRAYENDO' THEN 'EXTRACTING'
         WHEN 'CONFIRMANDO_ALTA' THEN 'READY'
         WHEN 'CARGANDO_LABWIN' THEN 'WRITING'
         WHEN 'CONFIRMADA' THEN 'DONE'
         ELSE state
       END
"""

# Reverse is lossy for COLLECTING (five wizard names collapsed). Park those
# rows in ELIGIENDO_SEDE — the earlier of the sede/DNI questions — so a
# downgrade never asks a patient to confirm a write whose data is gone.
_STATE_UNMAP = """
UPDATE conversations
   SET state = CASE state
         WHEN 'COLLECTING' THEN 'ELIGIENDO_SEDE'
         WHEN 'EXTRACTING' THEN 'EXTRAYENDO'
         WHEN 'READY' THEN 'CONFIRMANDO_ALTA'
         WHEN 'WRITING' THEN 'CARGANDO_LABWIN'
         WHEN 'DONE' THEN 'CONFIRMADA'
         ELSE state
       END
"""


def upgrade() -> None:
    op.create_table(
        "requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=True),
        sa.Column("slots", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("needed", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("confirm", sa.String(length=16), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=True),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_requests_conversation_id", "requests", ["conversation_id"])
    op.create_index(
        "ux_requests_one_open",
        "requests",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('DONE', 'NONE', 'HUMAN')"),
    )

    op.execute(_STATE_MAP)

    # Light backfill: one request per conversation that is mid-intake, so the
    # dossier has a row. Slots are left empty — testers `/reset` in-flight
    # chats rather than reconstructing wizard context.
    op.execute(
        """
        INSERT INTO requests (
            id, conversation_id, tenant_id, status, kind, slots, needed, confirm, order_id
        )
        SELECT
            gen_random_uuid(),
            c.id,
            c.tenant_id,
            c.state,
            CASE
                WHEN o.id IS NOT NULL THEN 'order_photo'
                WHEN COALESCE(c.context->'scratchpad'->'has_order'->>'value', '') = 'false'
                    THEN 'estudio_sin_orden'
                ELSE 'order_photo'
            END,
            '{}'::jsonb,
            ARRAY[]::text[],
            CASE WHEN c.state = 'READY' THEN 'pending' ELSE 'pending' END,
            o.id
        FROM conversations c
        LEFT JOIN LATERAL (
            SELECT id FROM orders
             WHERE conversation_id = c.id
             ORDER BY created_at DESC, id DESC
             LIMIT 1
        ) o ON true
        WHERE c.state IN ('COLLECTING', 'EXTRACTING', 'READY', 'WRITING')
        """
    )


def downgrade() -> None:
    op.drop_index("ux_requests_one_open", table_name="requests")
    op.drop_index("ix_requests_conversation_id", table_name="requests")
    op.drop_table("requests")
    op.execute(_STATE_UNMAP)
