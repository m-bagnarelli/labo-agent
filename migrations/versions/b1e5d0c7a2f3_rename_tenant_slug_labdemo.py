"""rename tenant slug galizia -> labdemo

The demo tenant is LAB DEMO; its slug follows. Renamed in place so staging
conversations, sedes and operators stay attached. Runs before the pre-deploy
seed, which then syncs `tenants*.json` by the new slug. No-op where the old
slug does not exist.

Revision ID: b1e5d0c7a2f3
Revises: a8f3c2e1b904
Create Date: 2026-09-23 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op

revision: str = "b1e5d0c7a2f3"
down_revision: Union[str, None] = "a8f3c2e1b904"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE tenants SET slug = 'labdemo' WHERE slug = 'galizia' "
        "AND NOT EXISTS (SELECT 1 FROM tenants WHERE slug = 'labdemo')"
    )


def downgrade() -> None:
    op.execute("UPDATE tenants SET slug = 'galizia' WHERE slug = 'labdemo'")
