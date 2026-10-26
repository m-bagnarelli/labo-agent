"""practice catalog: the laboratory does not do this practice (ADR 0103)

A LabWin practice the laboratory does not do (PPD, the biochemist 2026-10-24)
keeps its catalog row with `not_done`: the bot says «En el laboratorio no
hacemos …» and never loads it. Existing rows are done.

Revision ID: d4f2b8c1a6e3
Revises: c3d8a5e7f914
Create Date: 2026-10-26 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d4f2b8c1a6e3"
down_revision: Union[str, None] = "c3d8a5e7f914"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "practice_catalog",
        sa.Column("not_done", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("practice_catalog", "not_done")
