"""operator accounts: display name, forced password change, deactivation (ADR 0085)

`display_name` is what the panel shows («Tomada por Ana»); existing rows take
their username. `must_change_password` is set by an admin-issued temporary
password and blocks the console until the operator picks their own.
`disabled_at` deactivates an account without deleting the row other tables
point at (coverage revisions, aliases, case resolutions).

Revision ID: b4e8d2c61f05
Revises: a3f6d2b8c517
Create Date: 2026-10-18 21:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b4e8d2c61f05"
down_revision: Union[str, None] = "a3f6d2b8c517"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("operators", sa.Column("display_name", sa.String(length=128), nullable=True))
    op.execute("UPDATE operators SET display_name = username")
    op.alter_column("operators", "display_name", nullable=False)
    op.add_column(
        "operators",
        sa.Column(
            "must_change_password", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(
        "operators", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("operators", "disabled_at")
    op.drop_column("operators", "must_change_password")
    op.drop_column("operators", "display_name")
