"""Conversation FSM: states and valid transitions.

Pure domain, no I/O. State names are kept in Spanish where they are the
canonical vocabulary of the project spec (`DERIVADO_HUMANO`,
`CONTROLADO_POR_HUMANO`) and in English for the request-status states
introduced in ADR 0034. Transitions are decided exclusively by deterministic
code — never by the LLM.
"""

from enum import StrEnum

from app.domain.acts import (
    AckPhoto,
    AnswerFaq,
    AskSlot,
    Closing,
    ConfirmList,
    DialogueAct,
    Handoff,
    InvitePhoto,
    Refuse,
    Waiting,
)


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
# This table is authoritative: since ADR 0017 a transition it does not declare
# derives the conversation instead of being skipped, so a missing edge is a
# patient handed to a human, not a silent no-op. `ALLOWED_ACTS` below is the
# matching act catalog; `assert_acts_declared()` refuses to boot when the
# policy can emit an act this table does not allow in that status.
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
    ConversationState.DERIVADO_HUMANO: frozenset({ConversationState.INICIO}),
    # Operator returns control: conversation resumes wherever the operator left it.
    ConversationState.CONTROLADO_POR_HUMANO: frozenset(set(ConversationState)),
}


# Act types `decide()` may emit while the conversation is in this status.
# `_apply_decision` fails closed (derive) on anything else. The boot gate
# `assert_acts_declared` checks this table against `DECLARED_POLICY_ACTS`.
ALLOWED_ACTS: dict[ConversationState, frozenset[type[DialogueAct]]] = {
    ConversationState.INICIO: frozenset(
        {AnswerFaq, AskSlot, ConfirmList, InvitePhoto, AckPhoto, Handoff, Refuse, Closing}
    ),
    ConversationState.COLLECTING: frozenset(
        {AnswerFaq, AskSlot, ConfirmList, InvitePhoto, AckPhoto, Handoff, Refuse, Closing}
    ),
    ConversationState.EXTRACTING: frozenset(
        {Waiting, AckPhoto, InvitePhoto, AskSlot, AnswerFaq, ConfirmList, Closing, Handoff, Refuse}
    ),
    ConversationState.READY: frozenset(
        {ConfirmList, AskSlot, Waiting, AckPhoto, AnswerFaq, Handoff, Refuse, InvitePhoto}
    ),
    ConversationState.WRITING: frozenset({Waiting, Closing, AckPhoto, Handoff, Refuse}),
    ConversationState.DONE: frozenset(
        {AnswerFaq, InvitePhoto, AckPhoto, AskSlot, ConfirmList, Closing, Handoff, Refuse}
    ),
    # Unwired / human: the inbound pipeline never calls decide() here
    # (HUMAN_STATES silence; payments have no routes). Empty on purpose.
    ConversationState.ESPERANDO_PAGO: frozenset(),
    ConversationState.PAGO_CONFIRMADO: frozenset(),
    ConversationState.DERIVADO_HUMANO: frozenset(),
    ConversationState.CONTROLADO_POR_HUMANO: frozenset(),
}


def can_transition(current: ConversationState, target: ConversationState) -> bool:
    """Whether moving current → target is allowed. Cross-cutting states are
    always reachable; self-transitions are no-ops and always allowed."""
    if target == current:
        return True
    if target in CROSS_CUTTING_STATES:
        return True
    return target in VALID_TRANSITIONS.get(current, frozenset())


def act_allowed(state: ConversationState, act: DialogueAct | type[DialogueAct]) -> bool:
    """Whether `act` may be applied while the conversation is in `state`."""
    act_type = act if isinstance(act, type) else type(act)
    return act_type in ALLOWED_ACTS.get(state, frozenset())
