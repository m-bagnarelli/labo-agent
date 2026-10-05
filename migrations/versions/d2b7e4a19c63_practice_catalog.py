"""practice catalog (ADR 0071)

The laboratory's nomenclator, imported from LabWin's own export: abbreviation,
name, the weekdays each practice is done and the working days its result
takes. Replaces `mock_nomen_rows` (ADR 0069): outside production the catalog
is also the mock's Nomen, so the panel's per-row changes to it go away.

Revision ID: d2b7e4a19c63
Revises: c4f1a8d92e57
Create Date: 2026-10-05 20:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d2b7e4a19c63"
down_revision: Union[str, None] = "c4f1a8d92e57"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "practice_catalog",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("abrev", sa.String(length=32), nullable=False),
        sa.Column("nombre", sa.String(length=255), nullable=False),
        sa.Column("name_key", sa.String(length=255), nullable=False),
        sa.Column("realization_days", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("turnaround_days", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "abrev", name="uq_practice_tenant_abrev"),
    )
    op.drop_table("mock_nomen_rows")


def downgrade() -> None:
    op.create_table(
        "mock_nomen_rows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("abrev", sa.String(length=16), nullable=False),
        sa.Column("nombre", sa.String(length=255), nullable=False),
        sa.Column("name_key", sa.String(length=255), nullable=False),
        sa.Column("codigo", sa.String(length=32), nullable=False),
        sa.Column("precio", sa.String(length=32), nullable=False),
        sa.Column("operator_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("replaces", sa.String(length=300), nullable=True),
        sa.Column("hidden", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(["operator_id"], ["operators.id"]),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "replaces", name="uq_mock_nomen_tenant_replaces"),
    )
    op.create_index(
        "uq_mock_nomen_tenant_name",
        "mock_nomen_rows",
        ["tenant_id", "name_key"],
        unique=True,
        postgresql_where=sa.text("NOT hidden"),
    )
    op.drop_table("practice_catalog")
