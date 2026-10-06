"""Conversation FSM: states and valid transitions.

Pure domain, no I/O. State names are kept in Spanish where they are the
canonical vocabulary of the project spec (`DERIVADO_HUMANO`,
`CONTROLADO_POR_HUMANO`) and in English for the request-status states
introduced in ADR 0034. Transitions are decided exclusively by deterministic
code — never by the LLM.
"""

from enum import StrEnum

from app.domain.form import FormStatus, IntakeForm


class ConversationState(StrEnum):
    """Request status plus the human and reserved payment states.

    Wizard names (`ESPERANDO_ORDEN`, `ELIGIENDO_SEDE`, …) were collapsed in
    ADR 0034 onto the request form. General chat is `INICIO` (no open
    request) or `DONE` (a write already landed).
    """

    INICIO = "INICIO"
    COLLECTING = "COLLECTING"
    EXTRACTING = "EXTRACTING"
    READY = "READY"
    WRITING = "WRITING"
    DONE = "DONE"
    # Reserved for F4 (payments) — defined so adding payments never touches this FSM.
    ESPERANDO_PAGO = "ESPERANDO_PAGO"
    PAGO_CONFIRMADO = "PAGO_CONFIRMADO"
    # Cross-cutting, reachable from any state.
    DERIVADO_HUMANO = "DERIVADO_HUMANO"
    CONTROLADO_POR_HUMANO = "CONTROLADO_POR_HUMANO"


# States an operator/system can always jump to, from anywhere.
CROSS_CUTTING_STATES = frozenset(
    {ConversationState.DERIVADO_HUMANO, ConversationState.CONTROLADO_POR_HUMANO}
)

# Happy-path and lateral transitions. Cross-cutting targets are implicit and
# handled in can_transition().
#
VALID_TRANSITIONS: dict[ConversationState, frozenset[ConversationState]] = {
    ConversationState.INICIO: frozenset(
        {
            ConversationState.COLLECTING,
            ConversationState.EXTRACTING,
            ConversationState.READY,
            ConversationState.DONE,
        }
    ),
    ConversationState.COLLECTING: frozenset(
        {
            ConversationState.COLLECTING,
            ConversationState.EXTRACTING,
            ConversationState.READY,
            ConversationState.INICIO,
            ConversationState.DONE,
        }
    ),
    ConversationState.EXTRACTING: frozenset(
        {
            ConversationState.COLLECTING,
            ConversationState.READY,
            ConversationState.INICIO,
            ConversationState.EXTRACTING,
        }
    ),
    ConversationState.READY: frozenset(
        {
            ConversationState.WRITING,
            ConversationState.COLLECTING,
            ConversationState.EXTRACTING,
            ConversationState.INICIO,
            ConversationState.READY,
        }
    ),
    ConversationState.WRITING: frozenset(
        {
            ConversationState.DONE,
            ConversationState.EXTRACTING,
            ConversationState.INICIO,
        }
    ),
    ConversationState.DONE: frozenset(
        {
            ConversationState.INICIO,
            ConversationState.COLLECTING,
            ConversationState.EXTRACTING,
            ConversationState.READY,
            ConversationState.DONE,
        }
    ),
    ConversationState.ESPERANDO_PAGO: frozenset({ConversationState.PAGO_CONFIRMADO}),
    ConversationState.PAGO_CONFIRMADO: frozenset({ConversationState.DONE}),
    # DONE only when an operator closes the case with a hand-loaded order
    # (ADR 0065); COLLECTING only when an operator resolves the practices it
    # was handed off for and the bot resumes (ADR 0072).
    ConversationState.DERIVADO_HUMANO: frozenset(
        {ConversationState.INICIO, ConversationState.DONE, ConversationState.COLLECTING}
    ),
    # Operator returns control: conversation resumes wherever the operator left it.
    ConversationState.CONTROLADO_POR_HUMANO: frozenset(set(ConversationState)),
}


def can_transition(current: ConversationState, target: ConversationState) -> bool:
    """Whether moving current → target is allowed. Cross-cutting states are
    always reachable; self-transitions are no-ops and always allowed."""
    if target == current:
        return True
    if target in CROSS_CUTTING_STATES:
        return True
    return target in VALID_TRANSITIONS.get(current, frozenset())


def state_for_form(form: IntakeForm | None, current: ConversationState) -> ConversationState:
    """Conversation state that mirrors the request (ADR 0034/0061).

    An open request maps 1:1; a finished one is DONE; a handed-off one is
    DERIVADO_HUMANO. With no request the conversation stays in general chat
    (INICIO, or DONE after an alta).
    """
    if form is None or form.status is FormStatus.NONE:
        return (
            current
            if current in (ConversationState.INICIO, ConversationState.DONE)
            else (ConversationState.INICIO)
        )
    if form.status is FormStatus.HUMAN:
        return ConversationState.DERIVADO_HUMANO
    return ConversationState(form.status.value)
