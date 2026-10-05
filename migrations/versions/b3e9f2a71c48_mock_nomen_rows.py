"""mock nomen rows (ADR 0069)

Practices an admin adds to the mock LabWin's nomenclator from the panel.
Merged into Nomen only while the tenant's LabWin is `mock_labwin`.

Revision ID: b3e9f2a71c48
Revises: a7d3c91e5f28
Create Date: 2026-10-05 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b3e9f2a71c48"
down_revision: Union[str, None] = "a7d3c91e5f28"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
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
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["operator_id"], ["operators.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name_key", name="uq_mock_nomen_tenant_name"),
    )


def downgrade() -> None:
    op.drop_table("mock_nomen_rows")
