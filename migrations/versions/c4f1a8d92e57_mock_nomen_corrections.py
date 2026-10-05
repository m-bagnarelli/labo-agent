"""mock nomen corrections (ADR 0069)

Panel rows can now correct one of the mock's own Nomen rows (`replaces`) or
remove it (`hidden`). A hidden row keeps its name, so the per-tenant name
uniqueness only applies to visible rows.

Revision ID: c4f1a8d92e57
Revises: b3e9f2a71c48
Create Date: 2026-10-05 15:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4f1a8d92e57"
down_revision: Union[str, None] = "b3e9f2a71c48"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("mock_nomen_rows", sa.Column("replaces", sa.String(length=300), nullable=True))
    op.add_column(
        "mock_nomen_rows",
        sa.Column("hidden", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.drop_constraint("uq_mock_nomen_tenant_name", "mock_nomen_rows", type_="unique")
    op.create_index(
        "uq_mock_nomen_tenant_name",
        "mock_nomen_rows",
        ["tenant_id", "name_key"],
        unique=True,
        postgresql_where=sa.text("NOT hidden"),
    )
    op.create_unique_constraint(
        "uq_mock_nomen_tenant_replaces", "mock_nomen_rows", ["tenant_id", "replaces"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_mock_nomen_tenant_replaces", "mock_nomen_rows", type_="unique")
    op.drop_index("uq_mock_nomen_tenant_name", table_name="mock_nomen_rows")
    op.execute("DELETE FROM mock_nomen_rows WHERE replaces IS NOT NULL")
    op.create_unique_constraint(
        "uq_mock_nomen_tenant_name", "mock_nomen_rows", ["tenant_id", "name_key"]
    )
    op.drop_column("mock_nomen_rows", "hidden")
    op.drop_column("mock_nomen_rows", "replaces")
