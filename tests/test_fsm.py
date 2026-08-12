"""Conversation FSM transition rules."""

import itertools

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
    for current, target in itertools.pairwise(path):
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


def test_order_photo_paths():
    """F2.2: a photo can arrive mid-small-talk, and the outcome of the
    extraction routes back to general mode (retake) or forward to coverage."""
    assert can_transition(S.INICIO, S.EXTRAYENDO)
    assert can_transition(S.CONSULTA_GENERAL, S.EXTRAYENDO)
    assert can_transition(S.EXTRAYENDO, S.VERIFICANDO_COBERTURA)
    assert can_transition(S.EXTRAYENDO, S.CONSULTA_GENERAL)
    # A new photo during disambiguation restarts extraction; an unreadable
    # retake falls back to general mode from either state.
    assert can_transition(S.VERIFICANDO_COBERTURA, S.EXTRAYENDO)
    assert can_transition(S.VERIFICANDO_COBERTURA, S.CONSULTA_GENERAL)


def test_self_transition_is_noop_allowed():
    assert can_transition(S.PIDIENDO_DATOS, S.PIDIENDO_DATOS)
