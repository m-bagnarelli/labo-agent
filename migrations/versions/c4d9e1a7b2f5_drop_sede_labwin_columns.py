"""drop sede labwin columns (ADR 0109)

The sedes' LabWin API URL and the legacy token column go with the API: orders
leave as the InterChg TXT. Downgrade re-adds both nullable (the URL empty), so
it never needs data it cannot rebuild.

Revision ID: c4d9e1a7b2f5
Revises: b7c4e2f9a1d3
Create Date: 2026-12-16 18:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4d9e1a7b2f5"
down_revision: Union[str, None] = "b7c4e2f9a1d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("sedes", "labwin_bearer_token")
    op.drop_column("sedes", "labwin_base_url")


def downgrade() -> None:
    op.add_column(
        "sedes",
        sa.Column(
            "labwin_base_url", sa.String(length=512), server_default="", nullable=True
        ),
    )
    op.add_column(
        "sedes", sa.Column("labwin_bearer_token", sa.String(length=255), nullable=True)
    )
