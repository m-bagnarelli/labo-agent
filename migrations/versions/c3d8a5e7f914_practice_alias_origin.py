"""practice aliases: origin and removal mark (ADR 0098)

`origin` says who last wrote a synonym: `file` (the seed script) or `panel`
(an operator). The script updates only `file` rows. `deleted_at` marks a
synonym removed from the panel, kept so a reload of the file does not bring
it back. Rows an operator wrote (`operator_id` set) start as `panel`.

Revision ID: c3d8a5e7f914
Revises: b7e4f1a9c352
Create Date: 2026-10-23 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3d8a5e7f914"
down_revision: Union[str, None] = "b7e4f1a9c352"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "practice_aliases",
        sa.Column("origin", sa.String(length=8), server_default="file", nullable=False),
    )
    op.add_column(
        "practice_aliases", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute("UPDATE practice_aliases SET origin = 'panel' WHERE operator_id IS NOT NULL")


def downgrade() -> None:
    # Removed synonyms had no row before this revision.
    op.execute("DELETE FROM practice_aliases WHERE deleted_at IS NOT NULL")
    op.drop_column("practice_aliases", "deleted_at")
    op.drop_column("practice_aliases", "origin")
