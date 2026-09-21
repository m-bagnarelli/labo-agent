"""FAQ acts for the turn policy. Mixed into ``_Decide``.

Hours, coverage, prep, and mid-slot interleave. Routing (when to open a
request vs answer a FAQ) stays in ``turn``.
"""

from __future__ import annotations

from dataclasses import replace

from app.domain.acts import AnswerFaq, DialogueAct, Handoff, Refuse
from app.domain.conversation import ConversationState
from app.domain.tenant import Sede as SedeConfig
from app.domain.turn import TurnIntent
from app.services.coverage import match_insurer
from app.services.coverage_practice import PracticeCoverageVerdict, evaluate_practice_coverage
from app.services.opening_hours import hours_clause_for_day, hours_span, named_weekday
from app.services.turn_parse import match_sede, particular_price_asked
from app.services.turn_types import PolicyDecision
from app.services.validators import claimed_practice_names, match_practices, resolve_insurer

# Mid-step FAQs answered without spending a slot attempt.
MAX_DEVIATIONS = 3


class _FaqMixin:
    """Hours / coverage / prep FAQ plus interleave during a slot."""

    def _practices_named_this_turn(self) -> list[str]:
        """Study names Haiku claimed this message, categories stripped."""
        if self.form.proposal is None:
            return []
        return claimed_practice_names(list(self.form.proposal.entities.practices))

    def _practices_in_play(self) -> list[str]:
        """Studies named this turn, else already on the paper.

        Hours+study FAQ uses either source. Saving the string is not a
        Nomen match and does not claim "hacemos X".
        """
        names = self._practices_named_this_turn()
        if names:
            return names
        raw = self.form.facts.value_of("practices")
        if isinstance(raw, list):
            names = claimed_practice_names([str(n) for n in raw])
            if names:
                return names
        return claimed_practice_names(self.request.practices_list())

    def _hours_with_study(self) -> bool:
        """Named study + hours question or a weekday. Hours wins; no request."""
        if not self._practices_in_play():
            return False
        proposal = self.form.proposal
        if proposal is not None and proposal.intent == TurnIntent.FAQ_HOURS:
            return True
        return named_weekday(self.form.text or "") is not None

    def _matched_practice_labels(self, names: list[str]) -> list[str]:
        """Nomen display names for chat-claimed studies, or empty."""
        if self.gates.tables is None:
            return []
        matches = match_practices(claimed_practice_names(names), self.gates.tables.nomen)
        return [m.name or m.as_written for m in matches.matched]

    def _hours_faq(self) -> AnswerFaq:
        """Hours act: one sede, all sedes, or filtered by weekday."""
        mention = None
        if self.form.proposal is not None:
            mention = self.form.proposal.entities.sede_mention
        sede = match_sede(mention or self.form.text or "", self._sedes())
        weekday = named_weekday(self.form.text or "")
        if weekday:
            return self._hours_faq_for_weekday(weekday, sede)
        if sede is not None:
            return AnswerFaq(
                kind="hours",
                payload={"sede_name": sede.name, "hours": sede.opening_hours or ""},
            )
        rows = [{"sede_name": s.name, "hours": s.opening_hours or ""} for s in self._sedes()]
        return AnswerFaq(kind="hours", payload={"sedes": rows})

    def _hours_faq_for_weekday(self, weekday: str, sede: SedeConfig | None) -> AnswerFaq:
        """Only sedes whose curated hours include this weekday. Inherit text."""
        open_rows: list[dict[str, str]] = []
        for branch in self._sedes():
            clause = hours_clause_for_day(branch.opening_hours or "", weekday)
            if clause is None:
                continue
            open_rows.append({"sede_name": branch.name, "hours": hours_span(clause) or clause})
        if sede is not None:
            narrowed = [row for row in open_rows if row["sede_name"] == sede.name]
            if narrowed:
                open_rows = narrowed
        return AnswerFaq(kind="hours", payload={"weekday": weekday, "sedes": open_rows})

    def _policy_for_coverage_faq(
        self,
        state_target: ConversationState,
        *,
        context_updates: dict | None = None,
    ) -> PolicyDecision:
        """Wrap a coverage FAQ act; handoff if the act already is one."""
        act = self._coverage_faq()
        updates = context_updates or {}
        if isinstance(act, Handoff):
            return PolicyDecision(
                acts=(act,),
                state_target=state_target,
                derive=True,
                reason=act.reason,
                context_updates=updates,
            )
        if isinstance(act, AnswerFaq):
            act = replace(
                act,
                payload={
                    **act.payload,
                    "particular_asked": particular_price_asked(self.form.text, self.form.proposal),
                },
            )
        return PolicyDecision(acts=(act,), state_target=state_target, context_updates=updates)

    def _coverage_faq(self) -> DialogueAct:
        """Practice-scoped coverage if both study and insurer are known; else yes/no."""
        practice_names = self._practice_names_for_coverage_faq()
        insurer_mention = self._insurer_mention_for_coverage_faq()
        query = insurer_mention or (self.form.text or "")

        if practice_names and self._has_insurer_for_practice_faq(insurer_mention, query):
            return self._practice_scoped_coverage_faq(
                practice_names, insurer_mention or query, query
            )

        return self._insurer_only_coverage_faq(insurer_mention, query)

    def _practice_names_for_coverage_faq(self) -> list[str]:
        """Studies in this FAQ: this turn, else the open request, else scratchpad."""
        names: list[str] = []
        if self.form.proposal is not None:
            names.extend(self.form.proposal.entities.practices)
        names = claimed_practice_names(names)
        if not names:
            names = claimed_practice_names(self.request.practices_list())
        if not names:
            raw = self.form.facts.value_of("practices")
            if isinstance(raw, list):
                names = claimed_practice_names([str(n) for n in raw])
        return names

    def _insurer_only_coverage_faq(self, insurer_mention: str | None, query: str) -> DialogueAct:
        """Insurer-only coverage FAQ: yes/no of acceptance, never conditions_text.

        Ambiguous names are not guessed (empty payload asks them to specify).
        A named insurer with no sheet row is ``rejected`` (ADR 0051).
        """
        if self.knowledge.coverage_unavailable:
            return Handoff(kind="generic", reason="coverage unavailable")

        named = (insurer_mention or "").strip()
        needle = named or query
        match = match_insurer(list(self.knowledge.coverage), needle)
        if match is not None and match.entry is not None:
            return AnswerFaq(kind="coverage", payload={"name": match.entry.name})
        if match is not None and match.candidates:
            return AnswerFaq(kind="coverage", payload={})
        if named:
            return AnswerFaq(
                kind="coverage",
                payload={"verdict": "rejected", "as_written": named},
            )
        return AnswerFaq(kind="coverage", payload={})

    def _has_insurer_for_practice_faq(self, insurer_mention: str | None, query: str) -> bool:
        """True when this coverage FAQ has a unique sheet row for the insurer."""
        mention = (insurer_mention or "").strip()
        return resolve_insurer(list(self.knowledge.coverage), mention or query) is not None

    def _insurer_mention_for_coverage_faq(self) -> str | None:
        """Insurer name from proposal, scratchpad, request, or stored coverage."""
        if self.form.proposal is not None and self.form.proposal.entities.insurer_mention:
            return self.form.proposal.entities.insurer_mention
        fact = self.form.facts.get("insurer")
        if fact is not None:
            return str(fact.value)
        coverage_slot = self.request.slots.value_of("coverage")
        if coverage_slot:
            return str(coverage_slot)
        ctx = self.form.context.get("order_coverage") or {}
        if ctx.get("name"):
            return str(ctx.get("name"))
        return None

    def _practice_scoped_coverage_faq(
        self, practice_names: list[str], insurer_mention: str, query: str
    ) -> DialogueAct:
        """Yes/no (and excerpt) for one named study against one insurer."""
        entry = resolve_insurer(list(self.knowledge.coverage), insurer_mention)
        if entry is None:
            entry = resolve_insurer(list(self.knowledge.coverage), query)
        if entry is None:
            return AnswerFaq(
                kind="coverage",
                payload={"verdict": "rejected", "as_written": insurer_mention or query},
            )

        nomen = self.gates.tables.nomen if self.gates.tables is not None else []
        matches = match_practices(practice_names, nomen)
        if not matches.matched or matches.unmatched:
            return Handoff(
                kind="generic",
                reason="practice coverage FAQ: practice not matched in Nomen",
                dossier={
                    "insurer": entry.name,
                    "practices": practice_names,
                    "unmatched": list(matches.unmatched),
                },
            )

        primary = matches.matched[0]
        outcome = evaluate_practice_coverage(entry, primary)
        if outcome.verdict == PracticeCoverageVerdict.UNKNOWN:
            return Handoff(
                kind="generic",
                reason="practice coverage FAQ: conditions_text not interpretable",
                dossier={
                    "insurer": entry.name,
                    "practice": primary.as_written,
                },
            )

        return AnswerFaq(
            kind="coverage",
            payload={
                "scope": "practice",
                "name": entry.name,
                "practice": primary.as_written,
                "verdict": outcome.verdict.value,
                "excerpt": outcome.excerpt,
            },
        )

    def _prep_faq(self) -> AnswerFaq:
        """Preparation note for the studies in play, or an empty FAQ."""
        note = self.knowledge.preparation
        return AnswerFaq(kind="prep", payload={"note": note} if note else {})

    def _interleave_faq(
        self, *, pending: str, reask: DialogueAct, target: ConversationState
    ) -> PolicyDecision | None:
        """Answer a mid-slot FAQ from interpreter intent; then re-ask the slot.

        None means this was a failed attempt at the slot, not a FAQ.
        """
        asked = int(self.form.context.get("deviation_count", 0))
        if asked >= MAX_DEVIATIONS:
            return None
        proposal = self.form.proposal
        if proposal is None:
            return None
        faq: DialogueAct | None = None
        if proposal.intent == TurnIntent.FAQ_HOURS:
            faq = self._hours_faq()
        elif proposal.intent == TurnIntent.FAQ_COVERAGE:
            decision = self._policy_for_coverage_faq(
                target, context_updates={"deviation_count": asked + 1}
            )
            if decision.derive:
                return decision
            faq = decision.acts[0]
        elif proposal.intent == TurnIntent.FAQ_PREP:
            faq = self._prep_faq()
        elif proposal.intent == TurnIntent.OUT_OF_SCOPE:
            faq = Refuse(kind="out_of_scope")
        else:
            return None
        return PolicyDecision(
            acts=(faq, reask),
            state_target=target,
            context_updates={"deviation_count": asked + 1},
        )
