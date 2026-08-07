"""Conversation FSM transition rules."""

from app.domain.conversation import ConversationState as S
from app.domain.conversation import can_transition


def test_happy_path_is_valid():
    path = [
        S.INICIO,
        S.ESPERANDO_ORDEN,
        S.EXTRAYENDO,
        S.VERIFICANDO_COBERTURA,
        S.PIDIENDO_DATOS,
        S.CONFIRMACION_PACIENTE,
        S.CARGANDO_LABWIN,
        S.CONFIRMADA,
    ]
    for current, target in zip(path, path[1:]):
        assert can_transition(current, target), f"{current} -> {target} should be valid"


def test_cross_cutting_states_reachable_from_anywhere():
    for state in S:
        assert can_transition(state, S.DERIVADO_HUMANO)
        assert can_transition(state, S.CONTROLADO_POR_HUMANO)


def test_operator_can_return_control_to_any_state():
    for state in S:
        assert can_transition(S.CONTROLADO_POR_HUMANO, state)


def test_invalid_jumps_are_rejected():
    assert not can_transition(S.INICIO, S.CARGANDO_LABWIN)
    assert not can_transition(S.ESPERANDO_ORDEN, S.CONFIRMADA)
    assert not can_transition(S.CONFIRMADA, S.CARGANDO_LABWIN)


def test_patient_can_reject_summary_and_fix_data():
    assert can_transition(S.CONFIRMACION_PACIENTE, S.PIDIENDO_DATOS)


def test_self_transition_is_noop_allowed():
    assert can_transition(S.PIDIENDO_DATOS, S.PIDIENDO_DATOS)
