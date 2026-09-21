"""Coverage settlement and Nomen match. Mixed into ``_Decide``.

Photo-route insurer, gates, particular, and named-practice match.
"""

from __future__ import annotations

from dataclasses import replace

from app.domain.acts import AnswerFaq, AskSlot, Handoff
from app.domain.conversation import ConversationState
from app.domain.order import ExtractedPractice, OrderExtraction
from app.domain.request import RequestKind, RequestStatus, request_from_scratchpad
from app.domain.scratchpad import FactSource, Scratchpad
from app.providers.knowledge import CoverageEntry
from app.services.gates import GatesReport, run_gates
from app.services.turn_parse import PENDING_CONFIRM_KEY, coverage_dict, dni_in_play
from app.services.turn_types import PolicyDecision, _handoff
from app.services.validators import claimed_practice_names, match_practices, resolve_insurer


class _CoverageMixin:
    """Settle insurer/particular and match chat-named studies to Nomen."""

    def _route_read_order(self, extraction: OrderExtraction) -> PolicyDecision:
        """A usable photo: settle coverage or ask for the insurer."""
        context = self.form.context
        scratchpad = self.form.facts
        dni = dni_in_play(context, scratchpad)
        insurer = (extraction.insurer_name or "").strip()
        if self.request.kind is None:
            self.request = request_from_scratchpad(
                scratchpad, kind=RequestKind.ORDER_PHOTO, status=RequestStatus.COLLECTING
            )
        self.request.merge_scratchpad(scratchpad)
        if not insurer:
            settled = self._coverage_from_scratchpad(scratchpad, extraction, dni)
            if settled is not None:
                return settled
            return self._ask_insurer_open(dni=dni)
        match = self.form.insurer_match
        if match is not None and match.entry is not None:
            return self._settle_coverage(match.entry, dni, extraction)
        if match is not None and match.candidates:
            return self._ask_insurer_open(dni=dni, as_written=insurer)
        return self._reject_insurer(insurer, dni=dni)

    def _coverage_from_scratchpad(
        self, scratchpad: Scratchpad, extraction: OrderExtraction, dni: str | None
    ) -> PolicyDecision | None:
        """Settle from scratchpad insurer/particular, or None to ask open."""
        fact = scratchpad.get("insurer")
        entry = None
        if fact is not None:
            entry = resolve_insurer(list(self.knowledge.coverage), str(fact.value))
        if entry is not None and fact is not None and fact.source is not FactSource.INFERRED:
            return self._settle_coverage(entry, dni, extraction)
        if scratchpad.value_of("particular", FactSource.STATED) is True:
            return self._settle_particular(dni, extraction)
        if entry is not None:
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", mode="confirm_inferred", inferred_label=entry.name),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "obra_social",
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                    PENDING_CONFIRM_KEY: {"field": "insurer", "value": entry.name},
                },
            )
        return None

    def _ask_insurer_slot(self, extraction: OrderExtraction | None) -> PolicyDecision:
        """Next insurer question: confirm inferred, particular, or open ask."""
        scratchpad = self.form.facts
        fact = scratchpad.get("insurer")
        entry = None
        if fact is not None:
            entry = resolve_insurer(list(self.knowledge.coverage), str(fact.value))
        dni = dni_in_play(self.form.context, scratchpad)
        if entry is not None and fact is not None and fact.source is not FactSource.INFERRED:
            extraction = extraction or self._extraction_for_gates()
            if extraction is not None:
                return self._settle_coverage(entry, dni, extraction)
        if scratchpad.value_of("particular", FactSource.STATED) is True:
            return self._settle_particular(dni, extraction)
        if entry is not None:
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", mode="confirm_inferred", inferred_label=entry.name),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "obra_social",
                    PENDING_CONFIRM_KEY: {"field": "insurer", "value": entry.name},
                    "deviation_count": 0,
                },
            )
        return self._ask_insurer_open(dni=dni, extra={"deviation_count": 0})

    def _reject_insurer(self, as_written: str | None, *, dni: str | None) -> PolicyDecision:
        """Named insurer is not on the sheet: say no, keep the slot open."""
        written = (as_written or "").strip()
        return PolicyDecision(
            acts=(
                AnswerFaq(
                    kind="coverage",
                    payload={"verdict": "rejected", "as_written": written},
                ),
            ),
            state_target=ConversationState.COLLECTING,
            context_updates={
                "pending_question": "obra_social",
                "order_document_number": dni,
                "order_photo_attempts": 0,
                "pending_insurer_candidates": [],
            },
        )

    def _ask_insurer_open(
        self,
        *,
        dni: str | None,
        as_written: str | None = None,
        extra: dict | None = None,
    ) -> PolicyDecision:
        """Ask obra social with no shortlist. Ambiguous hits land here."""
        updates = {
            "pending_question": "obra_social",
            "order_document_number": dni,
            "order_photo_attempts": 0,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
        }
        if extra:
            updates.update(extra)
        written = (as_written or "").strip() or None
        return PolicyDecision(
            acts=(AskSlot(slot="insurer", mode="open", insurer_as_written=written),),
            state_target=ConversationState.COLLECTING,
            context_updates=updates,
        )

    # -- coverage settlement + gates ------------------------------------------

    def _settle_coverage(
        self, entry: CoverageEntry, dni: str | None, extraction: OrderExtraction
    ) -> PolicyDecision:
        """Record the insurer, run gates, then sede → DNI → confirm."""
        persistence = {
            "order_coverage": coverage_dict(entry),
            "order_document_number": dni,
            "order_photo_attempts": 0,
            "pending_question": None,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
        }
        self.request.slots.record("coverage", entry.name, FactSource.STATED)
        self.request.slots.record("particular", False, FactSource.STATED)
        extraction = extraction or self._extraction_for_gates()
        report: GatesReport | None = None
        if self.gates.unavailable:
            if not self.gates.report_only:
                return _handoff(
                    "gates_unavailable", "gate tables unavailable", context_updates=persistence
                )
        elif self.gates.tables is not None:
            report = run_gates(
                extraction,
                entry,
                nomen_rows=self.gates.tables.nomen,
                obrasoc_rows=self.gates.tables.obrasoc,
                medicos_rows=self.gates.tables.medicos,
                skip_doctor=self._skip_doctor(),
                skip_photo_order=self._skip_photo_order(),
            )
            if report.critical and not self.gates.report_only:
                return PolicyDecision(
                    acts=(
                        Handoff(
                            reason=f"critical gate finding: {report.findings}", kind="gates_failed"
                        ),
                    ),
                    derive=True,
                    reason=f"critical gate finding: {report.findings}",
                    context_updates=persistence,
                    order_validated_data=report.validated_data,
                )
        if report is not None:
            persistence["order_validated_data"] = report.validated_data
        merged_form = replace(self.form, context={**self.form.context, **persistence})
        decision = self._child(merged_form)._advance_flow(extraction=extraction)
        combined = dict(persistence)
        combined.update(decision.context_updates)
        return PolicyDecision(
            acts=decision.acts,
            state_target=decision.state_target,
            effects=decision.effects,
            derive=decision.derive,
            reason=decision.reason,
            context_updates=combined,
            order_validated_data=report.validated_data if report is not None else None,
        )

    def _settle_particular(
        self, dni: str | None, extraction: OrderExtraction | None
    ) -> PolicyDecision:
        """Record particular, run gates (no photo-order), then the chain."""
        persistence = {
            "order_coverage": {"name": "PARTICULAR", "particular": True},
            "order_document_number": dni,
            "order_photo_attempts": 0,
            "pending_question": None,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
        }
        self.request.slots.record("particular", True, FactSource.STATED)
        extraction = extraction or self._extraction_for_gates()
        report: GatesReport | None = None
        if self.gates.unavailable:
            if not self.gates.report_only:
                return _handoff(
                    "gates_unavailable", "gate tables unavailable", context_updates=persistence
                )
        elif self.gates.tables is not None and extraction is not None and extraction.practices:
            report = run_gates(
                extraction,
                None,
                nomen_rows=self.gates.tables.nomen,
                obrasoc_rows=self.gates.tables.obrasoc,
                medicos_rows=self.gates.tables.medicos,
                particular=True,
                skip_doctor=self._skip_doctor(),
                skip_photo_order=True,
            )
            if report.critical and not self.gates.report_only:
                return PolicyDecision(
                    acts=(
                        Handoff(
                            reason=f"critical gate finding: {report.findings}", kind="gates_failed"
                        ),
                    ),
                    derive=True,
                    reason=f"critical gate finding: {report.findings}",
                    context_updates=persistence,
                    order_validated_data=report.validated_data,
                )
        if report is not None:
            persistence["order_validated_data"] = report.validated_data
        merged_form = replace(self.form, context={**self.form.context, **persistence})
        decision = self._child(merged_form)._advance_flow(extraction=extraction)
        combined = dict(persistence)
        combined.update(decision.context_updates)
        return PolicyDecision(
            acts=decision.acts,
            state_target=decision.state_target,
            effects=decision.effects,
            derive=decision.derive,
            reason=decision.reason,
            context_updates=combined,
            order_validated_data=report.validated_data if report is not None else None,
        )

    def _extraction_for_gates(self) -> OrderExtraction | None:
        """Stored extraction, or a synthetic one from named practices."""
        if self.form.extraction is not None:
            return self.form.extraction
        practices: list[ExtractedPractice] = []
        for item in self.request.slots.value_of("practices") or []:
            if isinstance(item, str) and item.strip():
                practices.append(ExtractedPractice(name=item.strip()))
            elif isinstance(item, dict):
                name = (item.get("name") or item.get("as_written") or "").strip()
                if name:
                    practices.append(
                        ExtractedPractice(name=name, abbreviation=item.get("abbreviation"))
                    )
        if not practices:
            return None
        dni = self.request.slots.value_of("dni") or self.form.context.get("order_document_number")
        return OrderExtraction(
            is_medical_order=self.request.kind != RequestKind.ESTUDIO_SIN_ORDEN,
            document_number=str(dni) if dni else None,
            practices=practices,
        )

    def _synthetic_extraction_dump(self) -> dict | None:
        """Extraction dict for a sin-orden write that has no photo row yet."""
        extraction = self._extraction_for_gates()
        return extraction.model_dump() if extraction is not None else None

    def _match_named_practices(self, names: list[str]) -> PolicyDecision | None:
        """Match chat-named studies to Nomen.

        None means they landed on the paper (or there is nothing to match).
        A decision is a handoff. Categories and order-negation are stripped
        first. Unmatched names never become a catalog claim. Matched rows
        are written only when a request is already open.
        """
        cleaned = claimed_practice_names([str(n) for n in names])
        if not cleaned:
            return None
        if self.gates.unavailable and not self.gates.report_only:
            return _handoff("gates_unavailable", "gate tables unavailable")
        if self.gates.tables is None:
            if self.request.kind is not None:
                self.request.slots.record("practices", cleaned, FactSource.STATED)
            return None
        matches = match_practices(cleaned, self.gates.tables.nomen)
        if matches.unmatched:
            return _handoff(
                "unmatched_practice",
                "practice not found in Nomen",
                dossier={
                    "unmatched": list(matches.unmatched),
                    "matched": [m.as_written for m in matches.matched],
                },
            )
        if not matches.matched:
            return None
        value = [
            {
                "as_written": m.as_written,
                "abbreviation": m.abbreviation,
                "codigo": m.codigo,
                "name": m.name,
            }
            for m in matches.matched
        ]
        if self.request.kind is not None:
            self.request.slots.record("practices", value, FactSource.STATED)
        return None
