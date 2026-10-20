"""case_started_at: a conversation's case ends after 24 h without the patient (ADR 0090)

`conversations.case_started_at` marks where the current case begins: the agent
reads, and the dossier shows, only from there. Existing conversations start at
their creation, so nothing they hold is cut off. A request the patient left open
past the window is closed as `ABANDONED`, a closed status like DONE / NONE /
HUMAN, so the one-open-request index leaves it out too.

Revision ID: c9d3a5e7f210
Revises: b4e8d2a7c615
Create Date: 2026-10-20 18:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c9d3a5e7f210"
down_revision: Union[str, None] = "b4e8d2a7c615"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "case_started_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.execute("UPDATE conversations SET case_started_at = created_at")
    op.drop_index("ux_requests_one_open", table_name="requests")
    op.create_index(
        "ux_requests_one_open",
        "requests",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('DONE', 'NONE', 'HUMAN', 'ABANDONED')"),
    )


def downgrade() -> None:
    op.execute("UPDATE requests SET status = 'HUMAN' WHERE status = 'ABANDONED'")
    op.drop_index("ux_requests_one_open", table_name="requests")
    op.create_index(
        "ux_requests_one_open",
        "requests",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('DONE', 'NONE', 'HUMAN')"),
    )
    op.drop_column("conversations", "case_started_at")
