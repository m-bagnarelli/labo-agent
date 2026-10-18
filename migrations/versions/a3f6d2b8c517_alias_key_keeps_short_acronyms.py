"""remembered studies keyed by alias_key (ADR 0079 amendment)

`practice_aliases.name_key` was `spelling_key(written)`, which folds words of
four or five letters: ASTO keyed like AST, ATTG like ATG. It becomes
`alias_key(written)`, which keeps those words as written. The new key only
ever tells apart texts the old one merged, so no two existing rows can
collide on the unique constraint.

Imports `alias_key` from the app on purpose: the key must be exactly what the
matcher computes. Downgrade restores `spelling_key`.

Revision ID: a3f6d2b8c517
Revises: c7d3f9a2e148
Create Date: 2026-10-18 20:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a3f6d2b8c517"
down_revision: Union[str, None] = "c7d3f9a2e148"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _rekey(key) -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, written FROM practice_aliases")).all()
    for row_id, written in rows:
        bind.execute(
            sa.text("UPDATE practice_aliases SET name_key = :key WHERE id = :id"),
            {"key": key(written)[:255], "id": row_id},
        )


def upgrade() -> None:
    from app.services.gates import alias_key

    _rekey(alias_key)


def downgrade() -> None:
    from app.services.gates import spelling_key

    _rekey(spelling_key)
