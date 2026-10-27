"""coverage: per-order charges and a notice to the patient (ADR 0106)

An insurer's charges on top of the studies (APB, material descartable) and a
short text quoted to the patient. Existing rows have none.

Revision ID: e5a9c3f7b1d2
Revises: d4f2b8c1a6e3
Create Date: 2026-10-27 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "e5a9c3f7b1d2"
down_revision: Union[str, None] = "d4f2b8c1a6e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "coverage_entries",
        sa.Column(
            "order_charges",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )
    op.add_column(
        "coverage_entries",
        sa.Column("patient_notice", sa.Text(), server_default="", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("coverage_entries", "patient_notice")
    op.drop_column("coverage_entries", "order_charges")
