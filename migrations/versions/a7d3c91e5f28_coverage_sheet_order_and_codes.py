"""coverage keeps the sheet's order and both code columns (ADR 0067)

`position` is the row's place in the lab's own list: imports keep the file's
order instead of sorting by name. Existing rows start in name order. The
sheet's two code columns are stored as written: `mutual_code` joins
`labwin_code` (the effective ObraSoc code is LabWin, else Mutual). Existing
rows keep their merged code in `labwin_code` until the next import.

Revision ID: a7d3c91e5f28
Revises: f2c8a4d61b37
Create Date: 2026-09-28 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7d3c91e5f28"
down_revision: Union[str, None] = "f2c8a4d61b37"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "coverage_entries",
        sa.Column("mutual_code", sa.String(length=32), server_default="", nullable=False),
    )
    op.add_column(
        "coverage_entries",
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
    )
    op.execute(
        """
        UPDATE coverage_entries AS c SET position = o.rn
        FROM (
            SELECT id, row_number() OVER (PARTITION BY tenant_id ORDER BY name_key) - 1 AS rn
            FROM coverage_entries
        ) AS o
        WHERE c.id = o.id
        """
    )


def downgrade() -> None:
    op.drop_column("coverage_entries", "position")
    op.drop_column("coverage_entries", "mutual_code")
