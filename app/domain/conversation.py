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
    CONFIRMACION_PACIENTE = "CONFIRMACION_PACIENTE"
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
            ConversationState.ESPERANDO_ORDEN,
            # Unreadable / not-an-order: the patient is asked for a retake and the
            # conversation returns to general mode (the retry arrives as a new photo).
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.VERIFICANDO_COBERTURA: frozenset(
        {
            ConversationState.PIDIENDO_DATOS,
            ConversationState.CONFIRMACION_PACIENTE,
            # A new photo during disambiguation restarts the extraction, and an
            # unreadable retake sends the conversation back to general mode.
            ConversationState.EXTRAYENDO,
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.PIDIENDO_DATOS: frozenset({ConversationState.CONFIRMACION_PACIENTE}),
    ConversationState.CONFIRMACION_PACIENTE: frozenset(
        # Patient may reject the summary and go back to fixing data.
        {
            ConversationState.CARGANDO_LABWIN,
            ConversationState.PIDIENDO_DATOS,
            # F2 read-only closing: order prepared, back to general chat.
            ConversationState.CONSULTA_GENERAL,
        }
    ),
    ConversationState.CARGANDO_LABWIN: frozenset(
        {ConversationState.CONFIRMADA, ConversationState.ESPERANDO_PAGO}
    ),
    ConversationState.CONFIRMADA: frozenset(
        # A closed flow can start over.
        {
            ConversationState.INICIO,
            ConversationState.CONSULTA_GENERAL,
            ConversationState.ESPERANDO_ORDEN,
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
