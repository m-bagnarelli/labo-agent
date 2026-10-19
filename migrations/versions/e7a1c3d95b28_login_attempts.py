"""login_attempts: failed and successful panel logins, for the throttle (ADR 0087)

One row per login try. Failures in the last 15 minutes for one username from
one IP (since its last success), or from one IP overall, throttle further
tries. Rows older than a day are pruned on the way.

Revision ID: e7a1c3d95b28
Revises: f7a2c9d4e816
Create Date: 2026-10-19 09:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e7a1c3d95b28"
down_revision: Union[str, None] = "f7a2c9d4e816"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "login_attempts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("username_key", sa.String(length=64), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_login_attempts_user_ip", "login_attempts", ["username_key", "ip", "created_at"]
    )
    op.create_index("ix_login_attempts_ip", "login_attempts", ["ip", "created_at"])
    op.create_index("ix_login_attempts_created_at", "login_attempts", ["created_at"])


def downgrade() -> None:
    op.drop_table("login_attempts")
