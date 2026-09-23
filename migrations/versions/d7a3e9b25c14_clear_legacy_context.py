"""clear legacy conversation context (ADR 0061)

The tools engine keeps request facts only in `requests` (the form). The
scratchpad, the `_request` carry and the flat `order_*` / `pending_*` /
`*_attempts` keys in `conversations.context` are no longer read or
written; clear them so nothing stale looks like state. The column stays
(empty object) for now.

Revision ID: d7a3e9b25c14
Revises: c2f8a4d19e60
Create Date: 2026-09-23 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op

revision: str = "d7a3e9b25c14"
down_revision: Union[str, None] = "c2f8a4d19e60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE conversations SET context = '{}'::jsonb WHERE context <> '{}'::jsonb")


def downgrade() -> None:
    pass
