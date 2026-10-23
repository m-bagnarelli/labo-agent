"""practice prices hold the whole list (ADR 0097)

A study whose practices the laboratory has not confirmed yet is kept as a row
with no abbreviations and no `practices_key`, so the panel shows the whole
list; the bot quotes only rows with practices. `name_key` (the normalized
study name) is a row's identity from one list to the next.

Revision ID: b7e4f1a9c352
Revises: a4d8e2c61f73
Create Date: 2026-10-22 12:00:00.000000

"""

import unicodedata
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b7e4f1a9c352"
down_revision: Union[str, None] = "a4d8e2c61f73"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _normalize(text: str) -> str:
    """`app.providers.knowledge.normalize`, frozen here as of this revision."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.lower().split())


def upgrade() -> None:
    op.add_column("practice_prices", sa.Column("name_key", sa.String(length=255), nullable=True))
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, written FROM practice_prices")).all()
    for row_id, written in rows:
        bind.execute(
            sa.text("UPDATE practice_prices SET name_key = :key WHERE id = :id"),
            {"key": _normalize(written), "id": row_id},
        )
    op.alter_column("practice_prices", "name_key", nullable=False)
    op.create_unique_constraint(
        "uq_practice_price_tenant_name", "practice_prices", ["tenant_id", "name_key"]
    )
    op.drop_constraint("uq_practice_price_tenant_key", "practice_prices", type_="unique")
    op.alter_column("practice_prices", "practices_key", nullable=True)
    op.create_index(
        "uq_practice_price_tenant_key",
        "practice_prices",
        ["tenant_id", "practices_key"],
        unique=True,
        postgresql_where=sa.text("practices_key IS NOT NULL"),
    )


def downgrade() -> None:
    # Studies still to map had no row before this revision.
    op.execute("DELETE FROM practice_prices WHERE practices_key IS NULL")
    op.drop_index("uq_practice_price_tenant_key", table_name="practice_prices")
    op.alter_column("practice_prices", "practices_key", nullable=False)
    op.create_unique_constraint(
        "uq_practice_price_tenant_key", "practice_prices", ["tenant_id", "practices_key"]
    )
    op.drop_constraint("uq_practice_price_tenant_name", "practice_prices", type_="unique")
    op.drop_column("practice_prices", "name_key")
