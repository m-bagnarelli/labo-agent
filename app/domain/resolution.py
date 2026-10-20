"""How an operator closed a handed-off case (ADR 0065).

Pure domain, no I/O. The operator picks one outcome in the panel; code
decides what each one does to the conversation, the request and the order.
"""

from enum import StrEnum

from app.domain.conversation import ConversationState

# `orders.labwin_numero` is String(32).
PROTOCOL_MAX_LENGTH = 32


class CaseOutcome(StrEnum):
    # The operator loaded the order in LabWin by hand; carries the protocol.
    LOADED_BY_HAND = "loaded_by_hand"
    # Handled without an alta (a question, a visit to the sede, a call).
    RESOLVED_WITHOUT_ALTA = "resolved_without_alta"
    # Nothing to do: spam, a test, a patient who never came back.
    DISCARDED = "discarded"
    # Not an operator's: the system closed a request the patient left open for
    # `CASE_IDLE` (ADR 0090). Never offered in «Finalizar».
    ABANDONED = "abandoned"


def state_after(outcome: CaseOutcome) -> ConversationState:
    """Where the conversation lands. A hand-loaded order reads like any other
    alta (DONE); the rest go back to general chat with nothing open."""
    if outcome is CaseOutcome.LOADED_BY_HAND:
        return ConversationState.DONE
    return ConversationState.INICIO
