"""The PREINGRESO state: a case prepared for a manual LabWin load (ADR 0100).

Pure domain, no database. A laboratory without LabWin's API writes nothing, so
the case waits for reception in its own queue instead of ending as DONE.
"""

from app.domain.conversation import (
    CROSS_CUTTING_STATES,
    HELD_STATES,
    QUEUE_GROUP_STATES,
    ConversationState,
    QueueGroup,
    can_transition,
    state_for_form,
)
from app.domain.form import FormStatus, IntakeForm


def test_writing_can_reach_preingreso() -> None:
    assert can_transition(ConversationState.WRITING, ConversationState.PREINGRESO)


def test_preingreso_closes_through_a_human_outcome() -> None:
    # DONE: reception finalized it loaded_by_hand; INICIO: resolved without an alta.
    assert can_transition(ConversationState.PREINGRESO, ConversationState.DONE)
    assert can_transition(ConversationState.PREINGRESO, ConversationState.INICIO)


def test_preingreso_has_its_own_queue_group_and_is_not_open() -> None:
    assert QUEUE_GROUP_STATES[QueueGroup.PREINGRESO] == frozenset({ConversationState.PREINGRESO})
    # Not held by a person's generic groups, so it never leaks into OPEN... but it
    # is a human's task, so the queue shows it only through its own group.
    assert ConversationState.PREINGRESO not in CROSS_CUTTING_STATES
    assert ConversationState.PREINGRESO in HELD_STATES


def test_preingreso_is_not_expirable_by_idle() -> None:
    # EXPIRABLE_STATES is the bot's own waiting; a case with reception is not.
    from app.domain.conversation import EXPIRABLE_STATES

    assert ConversationState.PREINGRESO not in EXPIRABLE_STATES


def test_state_for_form_keeps_preingreso() -> None:
    # The request of a preingreso case is HUMAN (waiting for reception); mapping
    # it back must not turn the case into a generic handoff.
    form = IntakeForm()
    form.status = FormStatus.HUMAN
    assert state_for_form(form, ConversationState.PREINGRESO) is ConversationState.PREINGRESO
    # From any other state a HUMAN request is still a handoff.
    assert state_for_form(form, ConversationState.COLLECTING) is ConversationState.DERIVADO_HUMANO


def test_a_request_can_go_to_writing_without_a_summary():
    """There is no summary to confirm (ADR 0109): an open request goes
    straight to WRITING, and nothing enters the legacy READY."""
    for state in (
        ConversationState.INICIO,
        ConversationState.COLLECTING,
        ConversationState.EXTRACTING,
        ConversationState.DONE,
    ):
        assert can_transition(state, ConversationState.WRITING), state
        assert not can_transition(state, ConversationState.READY), state
