"""labwin exports (ADR 0109)

The InterChg TXT files an operator generates, the confirmed orders queued
for them and the per-sede protocol counter. New tables only; no existing
data changes.

Revision ID: b7c4e2f9a1d3
Revises: a1d6e3b9c7f2
Create Date: 2026-12-16 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b7c4e2f9a1d3"
down_revision: Union[str, None] = "a1d6e3b9c7f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "labwin_exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("sede_id", sa.Uuid(), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("order_count", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["sede_id"], ["sedes.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_labwin_exports_tenant_created", "labwin_exports", ["tenant_id", "created_at"]
    )
    op.create_table(
        "labwin_export_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("sede_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("held_reasons", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("export_id", sa.Uuid(), nullable=True),
        sa.Column("numero", sa.Integer(), nullable=True),
        sa.Column("sucursal", sa.Integer(), nullable=True),
        sa.Column(
            "queued_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["sede_id"], ["sedes.id"]),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"]),
        sa.ForeignKeyConstraint(["request_id"], ["requests.id"]),
        sa.ForeignKeyConstraint(["export_id"], ["labwin_exports.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id"),
        sa.UniqueConstraint("sede_id", "sucursal", "numero"),
    )
    op.create_index(
        "ix_labwin_export_items_tenant_status", "labwin_export_items", ["tenant_id", "status"]
    )
    op.create_table(
        "labwin_protocol_counters",
        sa.Column("sede_id", sa.Uuid(), nullable=False),
        sa.Column("sucursal", sa.Integer(), nullable=False),
        sa.Column("next_numero", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["sede_id"], ["sedes.id"]),
        sa.PrimaryKeyConstraint("sede_id", "sucursal"),
    )


def downgrade() -> None:
    op.drop_table("labwin_protocol_counters")
    op.drop_index("ix_labwin_export_items_tenant_status", table_name="labwin_export_items")
    op.drop_table("labwin_export_items")
    op.drop_index("ix_labwin_exports_tenant_created", table_name="labwin_exports")
    op.drop_table("labwin_exports")
