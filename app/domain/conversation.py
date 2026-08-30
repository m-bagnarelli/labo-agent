"""Conversation FSM: states and valid transitions.

Pure domain, no I/O. State names are kept in Spanish because they are the
canonical vocabulary of the project spec (CLAUDE.md). Transitions are decided
exclusively by deterministic code — never by the LLM.
"""

from enum import StrEnum


class ConversationState(StrEnum):
    INICIO = "INICIO"
    CONSULTA_GENERAL = "CONSULTA_GENERAL"
    ESPERANDO_ORDEN = "ESPERANDO_ORDEN"
    EXTRAYENDO = "EXTRAYENDO"
    VERIFICANDO_COBERTURA = "VERIFICANDO_COBERTURA"
    PIDIENDO_DATOS = "PIDIENDO_DATOS"
    # Two questions that used to share one state, told apart only by
    # context["pending_question"]. Splitting them is what lets the flow be read
    # off the state alone. Note the order the flow really asks in: sede comes
    # before the DNI, so ELIGIENDO_SEDE precedes PIDIENDO_DATOS despite the
    # names suggesting otherwise.
    #
    # Since the split, `pending_question` has no readers left — the state
    # answers what it used to. It is still written (and the split migration's
    # downgrade reads it), so treat it as a debugging breadcrumb, never as the
    # thing that decides a branch.
    ELIGIENDO_SEDE = "ELIGIENDO_SEDE"
    CONFIRMANDO_ALTA = "CONFIRMANDO_ALTA"
    # A patient who says no to the confirmation almost always wants to fix
    # something, not to talk to a person. This is where they say what.
    CORRIGIENDO_DATOS = "CORRIGIENDO_DATOS"
    CARGANDO_LABWIN = "CARGANDO_LABWIN"
    CONFIRMADA = "CONFIRMADA"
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
# patient handed to a human, not a silent no-op. `ROUTER_ROUTES` in
# app/services/inbound.py declares what the inbound router emits and the app
# refuses to boot if the two disagree — keep them in step.
VALID_TRANSITIONS: dict[ConversationState, frozenset[ConversationState]] = {
    ConversationState.INICIO: frozenset(
        # An order photo can arrive at any point of the small talk.
        {
            ConversationState.CONSULTA_GENERAL,
            ConversationState.ESPERANDO_ORDEN,
            ConversationState.EXTRAYENDO,
        }
    ),
    ConversationState.CONSULTA_GENERAL: frozenset(
        {ConversationState.INICIO, ConversationState.ESPERANDO_ORDEN, ConversationState.EXTRAYENDO}
    ),
    ConversationState.ESPERANDO_ORDEN: frozenset(
        {ConversationState.EXTRAYENDO, ConversationState.CONSULTA_GENERAL}
    ),
    ConversationState.EXTRAYENDO: frozenset(
        {
            ConversationState.VERIFICANDO_COBERTURA,
            # The extraction outcome resolves the coverage on its own (the order
            # named an insurer that matched) and the deterministic chain asks the
            # next missing thing straight away — sede, or the DNI the photo did
            # not carry. Both are applied while the conversation is still here.
            ConversationState.ELIGIENDO_SEDE,
            ConversationState.PIDIENDO_DATOS,
            # The returning patient: nothing clears order_sede_id and
            # order_document_number when an order closes (roadmap T9), so a
            # second photo can find both already in context, skip sede and DNI,
            # and land straight on the confirmation. Without this edge that
            # patient would derive.
            ConversationState.CONFIRMANDO_ALTA,
            ConversationState.ESPERANDO_ORDEN,
            # No practices / not-an-order: the patient is asked for a retake and
            # the conversation returns to general mode (the retry arrives as a
            # new photo). Identity missing is not a retake (ADR 0023).
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.VERIFICANDO_COBERTURA: frozenset(
        {
            ConversationState.PIDIENDO_DATOS,
            ConversationState.ELIGIENDO_SEDE,
            # Same returning-patient chain as above, entered from the text path.
            ConversationState.CONFIRMANDO_ALTA,
            # A new photo during disambiguation restarts the extraction, and an
            # unreadable retake sends the conversation back to general mode.
            ConversationState.EXTRAYENDO,
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.PIDIENDO_DATOS: frozenset(
        {
            ConversationState.CONFIRMANDO_ALTA,
            # A new photo always restarts the flow, whatever we were asking.
            ConversationState.EXTRAYENDO,
            # F2 read-only closing: order prepared, back to general chat.
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.ELIGIENDO_SEDE: frozenset(
        {
            # The sede answer resolves and the chain asks the next missing
            # thing: the DNI, or the confirmation when the DNI is already known.
            ConversationState.PIDIENDO_DATOS,
            ConversationState.CONFIRMANDO_ALTA,
            ConversationState.EXTRAYENDO,
            # F2 read-only closing: order prepared, back to general chat.
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.CONFIRMANDO_ALTA: frozenset(
        {
            ConversationState.CARGANDO_LABWIN,
            # "No" is a request to fix something, not to talk to a person.
            ConversationState.CORRIGIENDO_DATOS,
            ConversationState.EXTRAYENDO,
            # F2 read-only closing: order prepared, back to general chat.
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.CORRIGIENDO_DATOS: frozenset(
        {
            # Whichever field they name is cleared and the chain asks for it
            # again, then walks back up to the confirmation on its own.
            ConversationState.ELIGIENDO_SEDE,
            ConversationState.PIDIENDO_DATOS,
            ConversationState.EXTRAYENDO,
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.CARGANDO_LABWIN: frozenset(
        {
            ConversationState.CONFIRMADA,
            ConversationState.ESPERANDO_PAGO,
            # A photo sent while the write is in flight supersedes it.
            ConversationState.EXTRAYENDO,
        }
    ),
    ConversationState.CONFIRMADA: frozenset(
        # A closed flow can start over.
        {
            ConversationState.INICIO,
            ConversationState.CONSULTA_GENERAL,
            ConversationState.ESPERANDO_ORDEN,
            # The returning patient: a second order arrives as a bare photo,
            # with no conversational turn in between to pass through.
            ConversationState.EXTRAYENDO,
        }
    ),
    ConversationState.ESPERANDO_PAGO: frozenset({ConversationState.PAGO_CONFIRMADO}),
    ConversationState.PAGO_CONFIRMADO: frozenset({ConversationState.CONFIRMADA}),
    ConversationState.DERIVADO_HUMANO: frozenset({ConversationState.INICIO}),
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
