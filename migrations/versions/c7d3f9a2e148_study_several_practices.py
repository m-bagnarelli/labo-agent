"""a remembered study can be several practices (ADR 0079)

`practice_aliases.abrev`/`nombre` become `practices`, a list of
{"abrev", "nombre"}: «UROCULTIVO» → RDC + TIP + ATB. Existing rows become
one-item lists.

Revision ID: c7d3f9a2e148
Revises: b4e8d2c7a913
Create Date: 2026-10-06 20:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c7d3f9a2e148"
down_revision: Union[str, None] = "b4e8d2c7a913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "practice_aliases",
        sa.Column(
            "practices",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.execute(
        "UPDATE practice_aliases "
        "SET practices = jsonb_build_array(jsonb_build_object('abrev', abrev, 'nombre', nombre))"
    )
    op.alter_column("practice_aliases", "practices", server_default=None)
    op.drop_column("practice_aliases", "abrev")
    op.drop_column("practice_aliases", "nombre")


def downgrade() -> None:
    # A study remembered as several practices keeps only its first.
    op.add_column("practice_aliases", sa.Column("abrev", sa.String(length=32), nullable=True))
    op.add_column("practice_aliases", sa.Column("nombre", sa.String(length=255), nullable=True))
    op.execute(
        "UPDATE practice_aliases "
        "SET abrev = practices->0->>'abrev', nombre = coalesce(practices->0->>'nombre', '')"
    )
    op.execute("DELETE FROM practice_aliases WHERE abrev IS NULL")
    op.alter_column("practice_aliases", "abrev", nullable=False)
    op.alter_column("practice_aliases", "nombre", nullable=False)
    op.drop_column("practice_aliases", "practices")
