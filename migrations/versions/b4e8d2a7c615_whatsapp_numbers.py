"""whatsapp_numbers: a conversation belongs to the number the patient wrote to (ADR 0089)

Each tenant's single `wa_phone_number_id` becomes a row of `whatsapp_numbers`,
and every conversation of that tenant points at it. Conversations are keyed by
(tenant, number, patient) instead of (tenant, patient), so a staging number
lent to another laboratory starts fresh conversations there. Tenants without a
number leave their conversations with a null number.

Revision ID: b4e8d2a7c615
Revises: e7a1c3d95b28
Create Date: 2026-10-20 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b4e8d2a7c615"
down_revision: Union[str, None] = "e7a1c3d95b28"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_numbers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("phone_number_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("sede_id", sa.Uuid(), nullable=True),
        sa.Column("waba_id", sa.String(length=64), nullable=True),
        sa.Column("display_phone", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["sede_id"], ["sedes.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("phone_number_id"),
    )
    op.execute(
        """
        INSERT INTO whatsapp_numbers (id, phone_number_id, tenant_id)
        SELECT gen_random_uuid(), wa_phone_number_id, id
        FROM tenants
        WHERE wa_phone_number_id IS NOT NULL AND wa_phone_number_id <> ''
        """
    )
    op.add_column("conversations", sa.Column("whatsapp_number_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "conversations_whatsapp_number_id_fkey",
        "conversations",
        "whatsapp_numbers",
        ["whatsapp_number_id"],
        ["id"],
    )
    op.execute(
        """
        UPDATE conversations c
        SET whatsapp_number_id = n.id
        FROM whatsapp_numbers n
        WHERE n.tenant_id = c.tenant_id
        """
    )
    op.drop_constraint("conversations_tenant_id_wa_phone_key", "conversations", type_="unique")
    op.create_index(
        "uq_conversations_tenant_number_phone",
        "conversations",
        ["tenant_id", "whatsapp_number_id", "wa_phone"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_column("tenants", "wa_phone_number_id")


def downgrade() -> None:
    op.add_column("tenants", sa.Column("wa_phone_number_id", sa.String(length=64), nullable=True))
    op.execute(
        """
        UPDATE tenants t
        SET wa_phone_number_id = (
            SELECT n.phone_number_id FROM whatsapp_numbers n
            WHERE n.tenant_id = t.id ORDER BY n.created_at LIMIT 1
        )
        """
    )
    op.drop_index("uq_conversations_tenant_number_phone", table_name="conversations")
    # Fails if a tenant has the same patient on two numbers: merge those first.
    op.create_unique_constraint(
        "conversations_tenant_id_wa_phone_key", "conversations", ["tenant_id", "wa_phone"]
    )
    op.drop_constraint("conversations_whatsapp_number_id_fkey", "conversations", type_="foreignkey")
    op.drop_column("conversations", "whatsapp_number_id")
    op.drop_table("whatsapp_numbers")
