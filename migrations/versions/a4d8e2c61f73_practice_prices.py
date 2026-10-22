"""practice prices (ADR 0096)

The laboratory's particular price list: one row per study, a single practice
or several the list charges together, keyed by its sorted abbreviations so a
lookup matches the exact set. Loaded by `scripts.seed_practice_prices`, which
replaces a laboratory's whole list.

Revision ID: a4d8e2c61f73
Revises: e3a9c6f20b51
Create Date: 2026-10-21 18:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a4d8e2c61f73"
down_revision: Union[str, None] = "e3a9c6f20b51"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "practice_prices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("written", sa.String(length=255), nullable=False),
        sa.Column("abbreviations", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("practices_key", sa.String(length=255), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "practices_key", name="uq_practice_price_tenant_key"),
    )


def downgrade() -> None:
    op.drop_table("practice_prices")
