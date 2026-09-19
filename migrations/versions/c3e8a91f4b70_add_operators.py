"""add operators

One human login per row, bound to a tenant. Username is unique across the
product (case-insensitive) so the SPA form stays user + password. N operators
per laboratory are allowed. password_hash is scrypt, never plaintext.

Revision ID: c3e8a91f4b70
Revises: 9a1c4e77b820
Create Date: 2026-09-17 14:50:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3e8a91f4b70"
down_revision: Union[str, Sequence[str], None] = "9a1c4e77b820"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "operators",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_operators_tenant_id", "operators", ["tenant_id"])
    op.create_index(
        "ix_operators_username_lower",
        "operators",
        [sa.text("lower(username)")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_operators_username_lower", table_name="operators")
    op.drop_index("ix_operators_tenant_id", table_name="operators")
    op.drop_table("operators")
