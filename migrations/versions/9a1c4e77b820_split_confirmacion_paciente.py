"""split CONFIRMACION_PACIENTE into ELIGIENDO_SEDE and CONFIRMANDO_ALTA

One state answered two different questions — "which branch do you attend?" and
"shall I register the order?" — and the only thing telling them apart was
context->>'pending_question'. The state says it now, which is what lets the
flow be read off the FSM instead of off the context dict.

So the data move cannot be a blanket rename: it has to read the same
discriminator the code used to. A row waiting on the sede answer becomes
ELIGIENDO_SEDE; one waiting on the confirmation becomes CONFIRMANDO_ALTA.

Rows with neither value are the ambiguous remainder — a conversation parked in
the old state with no pending question, which the flow should not produce. They
go to ELIGIENDO_SEDE: it is the earlier of the two steps, so the worst case is
a patient re-asked which sede they attend, never one asked to confirm a write
whose data was never gathered.

Revision ID: 9a1c4e77b820
Revises: 6fdad03adc80
Create Date: 2026-08-22 20:10:00.000000

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '9a1c4e77b820'
down_revision: Union[str, Sequence[str], None] = '6fdad03adc80'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        UPDATE conversations
           SET state = CASE
                 WHEN context->>'pending_question' = 'confirmar' THEN 'CONFIRMANDO_ALTA'
                 ELSE 'ELIGIENDO_SEDE'
               END
         WHERE state = 'CONFIRMACION_PACIENTE'
        """
    )


def downgrade() -> None:
    """Downgrade schema.

    Both halves collapse back to the single state. `pending_question` is left
    untouched by the upgrade, so the old code rediscriminates on exactly the
    value it always used.
    """
    op.execute(
        """
        UPDATE conversations
           SET state = 'CONFIRMACION_PACIENTE'
         WHERE state IN ('ELIGIENDO_SEDE', 'CONFIRMANDO_ALTA')
        """
    )
