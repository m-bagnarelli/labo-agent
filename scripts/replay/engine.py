"""Turn-by-turn simulation: applies a `Brain`'s decisions to an in-memory FSM
snapshot. Mirrors the *pure* parts of `InboundService._apply_decision` —
fail-closed transitions (ADR 0017), context merge, history replay — with
none of its side effects: no session, no advisory lock, no outbox, no
commit. Nothing in this module imports SQLAlchemy or the outbox.

This is also where the seam pays off: this function takes any `Brain`, and
nothing here changes when Phase 4/5 swap `TodayDecideBrain` for one wrapping
`decide()`. Phase 6 adds two panel turn types (`take_control`,
`return_control`) applied here the same way `/admin` calls `handoff` —
they never reach the brain.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.conversation import ConversationState, can_transition
from app.domain.request import REQUEST_CONTEXT_KEY, load_request, resume_conversation_state
from app.services.handoff import DERIVATION_REPLY
from app.services.inbound import HUMAN_STATES

from .models import Brain, Decision, OldReply, ReplayTurn, Snapshot


@dataclass(frozen=True)
class TurnResult:
    turn: ReplayTurn
    patient_text: str  # display text: raw text, or "[imagen ...]" / "[resultado de extracción]"
    old_reply: str | None
    old_reply_note: str | None
    new_reply: str | None
    new_state: str
    derived: bool
    reason: str
    context_delta: dict = field(default_factory=dict)  # key -> (before, after)
    effects: tuple[str, ...] = ()


def _display_text(turn: ReplayTurn) -> str:
    if turn.type == "image":
        return f"[imagen{f' {turn.media_id}' if turn.media_id else ''}]"
    if turn.type == "extraction_outcome":
        return "[resultado de extracción — turno sintético, no llega por WhatsApp]"
    if turn.type == "take_control":
        return "[operador: tomó el hilo]"
    if turn.type == "return_control":
        return "[operador: devolvió el hilo]"
    return turn.text or ""


def _operator_result(
    turn: ReplayTurn,
    old_replies: dict[str, OldReply],
    *,
    new_state: str,
    reason: str,
) -> TurnResult:
    old = old_replies.get(turn.wa_message_id)
    return TurnResult(
        turn=turn,
        patient_text=_display_text(turn),
        old_reply=old.text if old else None,
        old_reply_note=old.note if old else None,
        new_reply=None,
        new_state=new_state,
        derived=False,
        reason=reason,
        context_delta={},
        effects=(),
    )


async def replay_conversation(
    brain: Brain,
    tenant_slug: str,
    conversation_id: str,
    turns: list[ReplayTurn],
    old_replies: dict[str, OldReply],
) -> list[TurnResult]:
    """Replays one conversation's turns against `brain`, starting from
    `ConversationState.INICIO` with empty context — same starting point
    `InboundService.handle` uses for a brand-new conversation. Never raises:
    a `Brain` that raises is treated exactly as `handle()` treats a crashing
    `_decide` (AGENTS.md principle 3) — derive, do not stop the run."""
    state = ConversationState.INICIO.value
    context: dict = {}
    history: list[dict] = []
    results: list[TurnResult] = []

    for turn in turns:
        # Operator take/return are panel actions, not patient turns. They
        # must run even while a human owns the chat — otherwise return_control
        # could never leave CONTROLADO_POR_HUMANO (ADR 0035).
        if turn.type == "take_control":
            state = ConversationState.CONTROLADO_POR_HUMANO.value
            results.append(
                _operator_result(
                    turn,
                    old_replies,
                    new_state=state,
                    reason="operator took control",
                )
            )
            continue
        if turn.type == "return_control":
            if state != ConversationState.CONTROLADO_POR_HUMANO.value:
                results.append(
                    _operator_result(
                        turn,
                        old_replies,
                        new_state=state,
                        reason=f"return_control from {state}",
                    )
                )
                continue
            form = load_request(context.get(REQUEST_CONTEXT_KEY))
            state = resume_conversation_state(form).value
            results.append(
                _operator_result(
                    turn,
                    old_replies,
                    new_state=state,
                    reason=f"operator returned control → {state}",
                )
            )
            continue
        # Mirrors handle()'s HUMAN_STATES gate exactly: once a real
        # conversation lands in DERIVADO_HUMANO or CONTROLADO_POR_HUMANO,
        # every later turn is persisted-and-silenced, never routed through
        # _decide at all — a human owns it now. A fixture/DB turn that comes
        # after a derive (e.g. a patient still typing after being handed
        # off) must not be misread as "the pipeline replied differently";
        # it never reached the pipeline, then or now.
        if state in {s.value for s in HUMAN_STATES}:
            old = old_replies.get(turn.wa_message_id)
            results.append(
                TurnResult(
                    turn=turn,
                    patient_text=_display_text(turn),
                    old_reply=old.text if old else None,
                    old_reply_note=old.note if old else None,
                    new_reply=None,
                    new_state=state,
                    derived=True,
                    reason="silenced: a human already owns this conversation",
                    context_delta={},
                    effects=(),
                )
            )
            continue

        snapshot = Snapshot(
            state=state,
            context=dict(context),
            history=list(history),
            tenant_slug=tenant_slug,
            conversation_id=conversation_id,
        )
        try:
            decision = await brain.decide(turn, snapshot)
        except Exception as exc:  # noqa: BLE001 — mirrors handle()'s universal net (AGENTS.md principle 3)
            decision = Decision(reply_body=None, derive=True, reason=f"brain raised: {exc!r}")

        context_before = dict(context)
        blocked = (
            not decision.derive
            and decision.target_state is not None
            and decision.target_state != state
            and not can_transition(
                ConversationState(state), ConversationState(decision.target_state)
            )
        )
        derived = decision.derive or blocked
        if decision.context_updates:
            context.update(decision.context_updates)

        if derived:
            new_state = ConversationState.DERIVADO_HUMANO.value
            # Mirrors _apply_decision exactly (ADR 0017): a blocked transition
            # always gets the fixed notice; a decision that derives on its own
            # keeps its own copy when it supplied one (notify=False there).
            new_reply = DERIVATION_REPLY if blocked else (decision.reply_body or DERIVATION_REPLY)
        else:
            new_state = decision.target_state or state
            new_reply = decision.reply_body  # None here is a legitimate silent turn

        # Mirrors MessageRepository.recent_history: only text turns replay
        # back into the window the LLM sees, patient then assistant.
        if turn.type == "text" and turn.text:
            history.append({"role": "user", "content": turn.text})
        if new_reply:
            history.append({"role": "assistant", "content": new_reply})

        context_delta = {
            key: (context_before.get(key), context.get(key))
            for key in set(context_before) | set(context)
            if context_before.get(key) != context.get(key)
        }

        old = old_replies.get(turn.wa_message_id)
        results.append(
            TurnResult(
                turn=turn,
                patient_text=_display_text(turn),
                old_reply=old.text if old else None,
                old_reply_note=old.note if old else None,
                new_reply=new_reply,
                new_state=new_state,
                derived=derived,
                reason=decision.reason,
                context_delta=context_delta,
                effects=decision.effects,
            )
        )
        state = new_state

    return results
