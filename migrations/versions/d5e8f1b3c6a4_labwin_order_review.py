"""labwin order review (ADR 0111)

An operator approves, corrects or rejects a queued order before it goes in a
file. New columns with defaults only; existing rows start as not reviewed,
which changes nothing unless the laboratory asks for approval.

Revision ID: d5e8f1b3c6a4
Revises: c4d9e1a7b2f5
Create Date: 2026-12-21 21:40:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d5e8f1b3c6a4"
down_revision: Union[str, None] = "c4d9e1a7b2f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "labwin_export_items"


def upgrade() -> None:
    op.add_column(
        TABLE, sa.Column("review", sa.String(16), nullable=False, server_default="pending")
    )
    op.add_column(TABLE, sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column(
        TABLE,
        sa.Column("corrections", postgresql.JSONB(), nullable=False, server_default="{}"),
    )
    op.add_column(TABLE, sa.Column("reviewed_by", sa.String(128), nullable=True))
    op.add_column(TABLE, sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("review_note", sa.Text(), nullable=True))


def downgrade() -> None:
    for column in (
        "review_note",
        "reviewed_at",
        "reviewed_by",
        "corrections",
        "version",
        "review",
    ):
        op.drop_column(TABLE, column)
