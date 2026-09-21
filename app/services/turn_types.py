"""Turn policy paper: the form, the lookups, the decision. No routing.

``decide()`` stays in ``turn``. This module exists so FAQ/slot helpers can
import ``PolicyDecision`` without a cycle.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.acts import DialogueAct, Handoff
from app.domain.conversation import ConversationState
from app.domain.order import OrderExtraction
from app.domain.reply import ReplyBrief
from app.domain.request import RequestForm
from app.domain.scratchpad import FactSource, Scratchpad
from app.domain.tenant import Tenant as TenantConfig
from app.domain.turn import TurnProposal
from app.providers.knowledge import CoverageEntry
from app.services.coverage import InsurerMatch
from app.services.gates import GateTables


@dataclass(frozen=True)
class TurnForm:
    """What the desk knows this turn.

    ``request`` is the durable paper; ``facts`` is the scratchpad. WhatsApp
    ``message_type`` plus two synthetics from the outbox:
    ``extraction_outcome``, ``write_outcome``.
    """

    state: ConversationState
    context: dict
    message_type: str
    text: str | None = None
    media_id: str | None = None
    tenant_slug: str = ""
    conversation_id: str = ""
    proposal: TurnProposal | None = None
    facts: Scratchpad = field(default_factory=Scratchpad)
    facts_changed: frozenset[str] = field(default_factory=frozenset)
    request: RequestForm = field(default_factory=RequestForm)
    extraction: OrderExtraction | None = None
    insurer_match: InsurerMatch | None = None
    order_id: str | None = None
    write_ok: bool | None = None
    protocol_number: str | None = None
    first_touch: bool = False

    def stated_now(self, field: str):
        """Value this turn put on the paper as ``stated``, or None."""
        if field not in self.facts_changed:
            return None
        fact = self.facts.get(field)
        return fact.value if fact is not None and fact.source is FactSource.STATED else None


@dataclass(frozen=True)
class Knowledge:
    """Lookups the caller already performed. Nothing is fetched here."""

    tenant: TenantConfig | None
    coverage: tuple[CoverageEntry, ...] = ()
    coverage_unavailable: bool = False
    write_path_wired: bool = False
    extraction_wired: bool = False
    preparation: str | None = None


@dataclass(frozen=True)
class Gates:
    """Pre-fetched LabWin tables, or why they cannot run.

    ``tables is None`` and not ``unavailable``: reader not wired, skip (never
    block). ``unavailable``: wired reader failed — derive unless ``report_only``.
    """

    tables: GateTables | None = None
    unavailable: bool = False
    report_only: bool = False


@dataclass
class PolicyDecision:
    """What ``decide()`` chose.

    ``brief`` feeds compose. Inbound maps ``effects`` onto outbox items.
    """

    acts: tuple[DialogueAct, ...]
    state_target: ConversationState | None = None
    effects: tuple[str, ...] = ()
    derive: bool = False
    reason: str = ""
    context_updates: dict = field(default_factory=dict)
    order_validated_data: dict | None = None
    request: RequestForm | None = None
    synthetic_extraction: dict | None = None
    brief: ReplyBrief | None = None


def _handoff(
    kind: str,
    reason: str,
    *,
    dossier: dict | None = None,
    context_updates: dict | None = None,
    mention: str | None = None,
) -> PolicyDecision:
    """Derive with a ``Handoff`` act. ``kind`` is the machine label."""
    dossier = dict(dossier or {})
    if mention is not None:
        dossier["mention"] = mention
    return PolicyDecision(
        acts=(Handoff(reason=reason, dossier=dossier, kind=kind),),  # type: ignore[arg-type]
        derive=True,
        reason=reason,
        context_updates=context_updates or {},
    )
