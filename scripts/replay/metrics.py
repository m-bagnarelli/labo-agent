"""Summary counters over a completed replay run.

Two counters — same/different and new/lost derives — need ground truth
(`old_reply`, the conversation's real final state) and fall back to
"unknown" rather than guessing when it is missing (almost always: an
LLM-authored historical turn replayed with `--llm off`). The third —
re-asked slots — needs none: it reruns the exact matchers
`decide()` uses (`app.services.turn.extract_dni`, `match_sede`) against every earlier
patient turn, so "the patient already said this" means precisely what it
would mean to that code, not a looser text heuristic.

Known false-positive shape, accepted rather than special-cased: those
matchers were built to parse a direct *answer* to a pending question, not to
detect an incidental mention in unrelated prose. "¿Hasta qué hora en Wilde?"
(a plain FAQ) makes `_match_sede` return the Wilde sede, same as "soy de
Wilde" would — so a later sede ask counts as a re-ask even though the
patient never stated their own sede, only asked about one. Conservative on
purpose: undercounting would hide exactly the regression this counter
exists to catch (see the ADR).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.tenant import Tenant as TenantConfig
from app.services.render import ORDER_ASK_DNI, ORDER_ASK_SEDE
from app.services.turn import extract_dni as _extract_dni
from app.services.turn import match_sede as _match_sede

from .engine import TurnResult

_SEDE_ASK_PREFIX = ORDER_ASK_SEDE.split("{")[0].strip()


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


def _asks_for_dni(reply: str) -> bool:
    return ORDER_ASK_DNI in reply


def _asks_for_sede(reply: str) -> bool:
    return reply.startswith(_SEDE_ASK_PREFIX)


@dataclass
class ConversationMetrics:
    conversation_id: str
    same: int = 0
    different: int = 0
    unknown: int = 0
    re_asked_slots: int = 0
    old_derived: bool = False
    new_derived: bool = False
    enqueue_writes: int = 0


@dataclass
class RunSummary:
    conversations: int = 0
    turns: int = 0
    same: int = 0
    different: int = 0
    unknown: int = 0
    new_derives: int = 0
    lost_derives: int = 0
    re_asked_slots: int = 0
    enqueue_writes: int = 0
    per_conversation: list[ConversationMetrics] = field(default_factory=list)


def summarize_conversation(
    conversation_id: str,
    results: list[TurnResult],
    tenant: TenantConfig,
    final_old_state: str,
) -> ConversationMetrics:
    metrics = ConversationMetrics(conversation_id=conversation_id)
    dni_already_said = False
    sede_already_said = False

    for result in results:
        if result.old_reply is None:
            metrics.unknown += 1
        elif _normalize_ws(result.old_reply) == _normalize_ws(result.new_reply or ""):
            metrics.same += 1
        else:
            metrics.different += 1

        if result.new_reply:
            if dni_already_said and _asks_for_dni(result.new_reply):
                metrics.re_asked_slots += 1
            if sede_already_said and _asks_for_sede(result.new_reply):
                metrics.re_asked_slots += 1

        if result.turn.type == "text" and result.turn.text:
            if not dni_already_said and _extract_dni(result.turn.text) is not None:
                dni_already_said = True
            if not sede_already_said and _match_sede(result.turn.text, tenant.sedes) is not None:
                sede_already_said = True

    metrics.new_derived = bool(results) and results[-1].new_state == "DERIVADO_HUMANO"
    metrics.old_derived = final_old_state == "DERIVADO_HUMANO"
    metrics.enqueue_writes = sum(1 for result in results if "labwin_create_order" in result.effects)
    return metrics


def build_run_summary(per_conversation: list[ConversationMetrics], turn_count: int) -> RunSummary:
    summary = RunSummary(
        conversations=len(per_conversation), turns=turn_count, per_conversation=per_conversation
    )
    for metrics in per_conversation:
        summary.same += metrics.same
        summary.different += metrics.different
        summary.unknown += metrics.unknown
        summary.re_asked_slots += metrics.re_asked_slots
        summary.enqueue_writes += metrics.enqueue_writes
        if metrics.new_derived and not metrics.old_derived:
            summary.new_derives += 1
        if metrics.old_derived and not metrics.new_derived:
            summary.lost_derives += 1
    return summary
