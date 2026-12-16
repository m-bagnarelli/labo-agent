"""Conversation FSM: states and valid transitions.

Pure domain, no I/O. State names are kept in Spanish where they are the
canonical vocabulary of the project spec (`DERIVADO_HUMANO`,
`CONTROLADO_POR_HUMANO`) and in English for the request-status states
introduced in ADR 0034. Transitions are decided exclusively by deterministic
code — never by the LLM.
"""

from datetime import timedelta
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
    # Prepared, not written (ADR 0100): the order waits for the sede's LabWin
    # TXT and reception imports it (ADR 0109). Every laboratory's close.
    PREINGRESO = "PREINGRESO"
    # Reserved for F4 (payments) — defined so adding payments never touches this FSM.
    ESPERANDO_PAGO = "ESPERANDO_PAGO"
    PAGO_CONFIRMADO = "PAGO_CONFIRMADO"
    # Cross-cutting, reachable from any state.
    DERIVADO_HUMANO = "DERIVADO_HUMANO"
    CONTROLADO_POR_HUMANO = "CONTROLADO_POR_HUMANO"


# A case ends after this long without a message from the patient (ADR 0090):
# WhatsApp's customer service window, past which only templates can be sent.
# The next patient message starts a new case.
CASE_IDLE = timedelta(hours=24)

# Waiting on the patient with the bot in charge: what `CASE_IDLE` closes as
# abandoned. A person's states (handed off, taken) are never closed by time,
# and EXTRACTING / WRITING are the system's own (the watchdog's, T7).
EXPIRABLE_STATES = frozenset({ConversationState.COLLECTING, ConversationState.READY})

# General chat: where a patient back after `CASE_IDLE` starts a new case.
CASE_START_STATES = frozenset({ConversationState.INICIO, ConversationState.DONE})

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
            # A laboratory without LabWin's API skips READY (2026-10-26).
            ConversationState.WRITING,
            ConversationState.DONE,
        }
    ),
    ConversationState.COLLECTING: frozenset(
        {
            ConversationState.COLLECTING,
            ConversationState.EXTRACTING,
            ConversationState.READY,
            # A laboratory without LabWin's API skips READY (2026-10-26).
            ConversationState.WRITING,
            ConversationState.INICIO,
            ConversationState.DONE,
        }
    ),
    ConversationState.EXTRACTING: frozenset(
        {
            ConversationState.COLLECTING,
            ConversationState.READY,
            # A laboratory without LabWin's API skips READY (2026-10-26).
            ConversationState.WRITING,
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
            ConversationState.PREINGRESO,
            ConversationState.EXTRACTING,
            ConversationState.INICIO,
        }
    ),
    # DONE when reception closes the case with the hand-loaded order and its
    # protocol (ADR 0065); INICIO when it is resolved without an alta.
    ConversationState.PREINGRESO: frozenset(
        {
            ConversationState.DONE,
            ConversationState.INICIO,
            ConversationState.COLLECTING,
        }
    ),
    ConversationState.DONE: frozenset(
        {
            ConversationState.INICIO,
            ConversationState.COLLECTING,
            ConversationState.EXTRACTING,
            ConversationState.READY,
            # A laboratory without LabWin's API skips READY (2026-10-26).
            ConversationState.WRITING,
            ConversationState.DONE,
        }
    ),
    ConversationState.ESPERANDO_PAGO: frozenset({ConversationState.PAGO_CONFIRMADO}),
    ConversationState.PAGO_CONFIRMADO: frozenset({ConversationState.DONE}),
    # DONE only when an operator closes the case with a hand-loaded order
    # (ADR 0065); COLLECTING only when an operator resolves the practices it
    # was handed off for and the bot resumes (ADR 0073).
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


class QueueGroup(StrEnum):
    """The operator queue's «Estado» filter: what a person does with the
    conversation, not the FSM step it is on. EXTRACTING / WRITING last seconds
    (ADR 0047), so filtering by exact state mostly showed an empty queue."""

    HUMAN = "human"
    TAKEN = "taken"
    # Prepared but not written: queued for the LabWin TXT (ADR 0100/0109).
    PREINGRESO = "preingreso"
    OPEN = "open"
    CLOSED = "closed"


# A person's groups are states. CLOSED is not: a case is closed when it ended —
# an alta (DONE) or an operator's «Finalizar» back to general chat (INICIO with a
# resolution) — and the patient has not written since (`ConversationRepository`).
# OPEN is the rest, so a new state (e.g. F4 payments) lands there.
QUEUE_GROUP_STATES: dict[QueueGroup, frozenset[ConversationState]] = {
    QueueGroup.HUMAN: frozenset({ConversationState.DERIVADO_HUMANO}),
    QueueGroup.TAKEN: frozenset({ConversationState.CONTROLADO_POR_HUMANO}),
    QueueGroup.PREINGRESO: frozenset({ConversationState.PREINGRESO}),
}
HELD_STATES: frozenset[ConversationState] = frozenset().union(*QUEUE_GROUP_STATES.values())


def state_for_form(form: IntakeForm | None, current: ConversationState) -> ConversationState:
    """Conversation state that mirrors the request (ADR 0034/0061).

    An open request maps 1:1; a finished one is DONE; a handed-off one is
    DERIVADO_HUMANO. With no request the conversation stays in general chat
    (INICIO, or DONE after an alta). A PREINGRESO case keeps its state: its
    request is HUMAN (waiting for reception) but it is not a generic handoff
    (ADR 0100).
    """
    if form is None or form.status in (FormStatus.NONE, FormStatus.ABANDONED):
        return (
            current
            if current in (ConversationState.INICIO, ConversationState.DONE)
            else (ConversationState.INICIO)
        )
    if form.status is FormStatus.HUMAN:
        if current is ConversationState.PREINGRESO:
            return ConversationState.PREINGRESO
        return ConversationState.DERIVADO_HUMANO
    return ConversationState(form.status.value)
