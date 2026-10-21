"""practice_aliases.requires_any: a study that only holds next to others (ADR 0091)

«TG» on an order is triglycerides when the same order asks for a lipid profile,
and nothing certain otherwise. A remembered study can now carry the practices
the order must also have, any of them (`["COL", "HDR", "HDL", "LDL"]`); null,
as every existing row, means always.

Revision ID: d1f6b3a8c492
Revises: c9d3a5e7f210
Create Date: 2026-10-21 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d1f6b3a8c492"
down_revision: Union[str, None] = "c9d3a5e7f210"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "practice_aliases",
        sa.Column("requires_any", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("practice_aliases", "requires_any")
