"""coverage in postgres (ADR 0067)

The insurer coverage list moves from a Google Sheet to Postgres, per tenant:
`coverage_entries` holds the current list, `coverage_revisions` every change
with the full list afterwards (restorable). `operators.role` separates who may
edit the laboratory's configuration (admin) from who only reads it.

Revision ID: f2c8a4d61b37
Revises: e5b1c7f30a92
Create Date: 2026-09-26 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f2c8a4d61b37"
down_revision: Union[str, None] = "e5b1c7f30a92"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "operators",
        sa.Column("role", sa.String(length=16), server_default="operator", nullable=False),
    )
    op.create_table(
        "coverage_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("name_key", sa.String(length=255), nullable=False),
        sa.Column("acronym", sa.String(length=64), nullable=False),
        sa.Column("conditions_text", sa.Text(), nullable=False),
        sa.Column("requires_authorization", sa.Boolean(), nullable=False),
        sa.Column("order_validity_days", sa.Integer(), nullable=True),
        sa.Column("accepts_photo_order", sa.Boolean(), nullable=False),
        sa.Column("labwin_code", sa.String(length=32), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name_key", name="uq_coverage_tenant_name"),
    )
    op.create_table(
        "coverage_revisions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("operator_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["operator_id"], ["operators.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_coverage_revisions_tenant_id", "coverage_revisions", ["tenant_id", "id"]
    )


def downgrade() -> None:
    op.drop_index("ix_coverage_revisions_tenant_id", table_name="coverage_revisions")
    op.drop_table("coverage_revisions")
    op.drop_table("coverage_entries")
    op.drop_column("operators", "role")
