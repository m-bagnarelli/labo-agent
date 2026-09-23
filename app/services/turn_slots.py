"""Slot answers and the compute_needed chain. Mixed into ``_Decide``.

Libretto (inferred yes/no, retry, handoff) plus collecting dispatch.
Coverage settlement stays in ``turn_coverage``.
"""

from __future__ import annotations

from dataclasses import replace

from app.domain.acts import AskSlot, Closing, ConfirmList, DialogueAct, InvitePhoto, Waiting
from app.domain.conversation import ConversationState
from app.domain.order import OrderExtraction
from app.domain.request import ConfirmStatus, RequestKind
from app.domain.scratchpad import SCRATCHPAD_KEY, FactSource, load_scratchpad
from app.domain.tenant import Sede as SedeConfig
from app.providers.knowledge import CoverageEntry, normalize
from app.services.coverage import match_insurer
from app.services.gates import is_administrative_practice
from app.services.order_intent import detect_order_negation
from app.services.turn_parse import (
    PENDING_CONFIRM_KEY,
    dni_in_play,
    dni_last4,
    extract_dni,
    is_particular_reply,
    match_correction,
    match_sede,
    pending_confirm,
)
from app.services.turn_types import PolicyDecision, _handoff
from app.services.validators import claimed_practice_names, resolve_insurer

# Tries per question before a human (ADR 0020). Not one global budget.
MAX_ATTEMPTS: dict[str, int] = {
    "foto": 2,
    "obra_social": 3,
    "sede": 3,
    "dni": 3,
    "confirmar": 3,
    "corregir": 3,
}

_CONFIRM_YES = frozenset(
    {
        "si",
        "sí",
        "dale",
        "dale que si",
        "ok",
        "okey",
        "confirmo",
        "confirmado",
        "de acuerdo",
        "adelante",
        "perfecto",
        "listo",
        "buenisimo",
        "genial",
    }
)
_CONFIRM_NO = frozenset(
    {
        "no",
        "no dale",
        "no, gracias",
        "no gracias",
        "no quiero",
        "parate",
        "no me interesa",
        "dejalo",
        "no, no",
    }
)


class _SlotsMixin:
    """Collecting dispatch, slot parsers, confirmation, and ``_advance_flow``."""

    def _collecting_text(self) -> PolicyDecision:
        """Slot-filling while a request is open.

        This utterance answers the slot already on the table (confirm
        or ``pending_question``). When nothing is on the table,
        opportunistic fills run, then ``_advance_flow`` asks ``compute_needed``.
        The same line is never re-parsed as the next hole.
        """
        slot = self._asked_slot()
        if slot == "insurer":
            return self._verifying_text()
        if slot == "dni":
            return self._datos_text()
        if slot == "sede":
            return self._sede_text()
        if slot == "correction":
            return self._correccion_text()
        if slot == "practices":
            return self._practices_text()
        if self.request.kind == RequestKind.ORDER_PHOTO and not self.request.practices_list():
            decision = self._answer_in_general(
                no_order_hint=self.form.proposal is not None
                and self.form.proposal.entities.has_order is False
            )
            return replace(decision, state_target=ConversationState.COLLECTING)
        names: list[str] = []
        if self.form.proposal is not None:
            names = claimed_practice_names(list(self.form.proposal.entities.practices))
        blocked = self._match_named_practices(names) if names else None
        if blocked is not None:
            return blocked
        if is_particular_reply(self.form.text or "") or (
            self.form.proposal is not None and self.form.proposal.entities.particular is True
        ):
            return self._settle_particular(
                dni_in_play(self.form.context, self.form.facts), self.form.extraction
            )
        return self._advance_flow()

    def _asked_slot(self) -> str | None:
        """Which slot this utterance answers, or None to ask ``compute_needed``.

        ``pending_question`` is the hint inbound uses for stated vs inferred.
        Overlays (inferred yes/no) win so a «sí» is not
        parsed as a fresh value for a later hole.
        """
        context = self.form.context
        pending = context.get("pending_question")
        if (
            pending_confirm(context, "insurer") is not None
            or pending in ("obra_social", "insurer")
            or context.get("pending_insurer_candidates")
        ):
            return "insurer"
        if pending_confirm(context, "dni") is not None or pending == "dni":
            return "dni"
        if pending_confirm(context, "sede") is not None or pending == "sede":
            return "sede"
        if pending in ("corregir", "correction"):
            return "correction"
        if pending == "practices":
            return "practices"
        return None

    def _practices_text(self) -> PolicyDecision:
        """Answer (or re-ask) the study-name slot."""
        proposal = self.form.proposal
        names = (
            claimed_practice_names(list(proposal.entities.practices))
            if proposal is not None
            else []
        )
        text = (self.form.text or "").strip()
        if not names:
            if text and not detect_order_negation(text) and extract_dni(text) is None:
                names = claimed_practice_names([text])
        if not names and detect_order_negation(text):
            # "no tengo orden" fills has_order, it is not a Nomen miss.
            asked = self._interleave_faq(
                pending="¿Qué estudio te querés hacer?",
                reask=AskSlot(slot="practices", mode="open"),
                target=ConversationState.COLLECTING,
            )
            if asked is not None:
                return asked
            return PolicyDecision(
                acts=(AskSlot(slot="practices", mode="open"),),
                state_target=ConversationState.COLLECTING,
            )
        blocked = self._match_named_practices(names)
        if blocked is not None:
            return blocked
        if self.request.practices_list():
            return self._advance_flow()
        return self._retry_slot(
            pending_copy="¿Qué estudio te querés hacer?",
            reask=AskSlot(slot="practices", mode="open"),
            invalid_reask=AskSlot(slot="practices", mode="open", invalid=True),
            attempts_key="practice_attempts",
            max_key="obra_social",
            handoff_kind="unmatched_practice",
            handoff_reason="practices not resolved after attempts",
        )

    # -- slot answers ---------------------------------------------------------

    def _answer_inferred(
        self,
        field: str,
        *,
        on_yes,
        forget: str,
        reask: DialogueAct,
        pending_question: str,
    ) -> PolicyDecision | None:
        """Yes/no on an inferred value. None = not on the table, or not a yes/no.

        A non-yes/no answer falls through so the slot parser can still accept
        a fresh value (a DNI typed instead of «sí»).
        """
        pending = pending_confirm(self.form.context, field)
        if pending is None:
            return None
        answer = normalize(self.form.text or "")
        if answer in _CONFIRM_YES:
            return on_yes(pending)
        if answer in _CONFIRM_NO:
            scratchpad = load_scratchpad(self.form.context)
            scratchpad.forget(forget)
            return PolicyDecision(
                acts=(reask,),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": pending_question,
                    PENDING_CONFIRM_KEY: None,
                    SCRATCHPAD_KEY: scratchpad.as_context(),
                },
            )
        return None

    def _retry_slot(
        self,
        *,
        pending_copy: str,
        reask: DialogueAct,
        invalid_reask: DialogueAct,
        attempts_key: str,
        max_key: str,
        handoff_kind: str,
        handoff_reason: str,
        extra_handoff: dict | None = None,
        target: ConversationState = ConversationState.COLLECTING,
        skip_faq: bool = False,
    ) -> PolicyDecision:
        """FAQ interleave, else another attempt, else handoff. One libretto per slot."""
        if not skip_faq:
            asked = self._interleave_faq(
                pending=pending_copy,
                reask=reask,
                target=target,
            )
            if asked is not None:
                return asked
        attempts = int(self.form.context.get(attempts_key, 0)) + 1
        if attempts < MAX_ATTEMPTS[max_key]:
            return PolicyDecision(
                acts=(invalid_reask,),
                state_target=target,
                context_updates={attempts_key: attempts},
            )
        updates = {attempts_key: 0, "pending_question": None}
        if extra_handoff:
            updates.update(extra_handoff)
        return _handoff(handoff_kind, handoff_reason, context_updates=updates)

    def _accept_insurer(
        self,
        entry: CoverageEntry,
        extraction: OrderExtraction | None,
        *,
        clear_confirm: bool = False,
    ) -> PolicyDecision:
        """Named insurer landed: need practices, or settle coverage."""
        if extraction is None or not extraction.practices:
            updates: dict = {"pending_question": "practices"}
            if clear_confirm:
                updates[PENDING_CONFIRM_KEY] = None
            return PolicyDecision(
                acts=(AskSlot(slot="practices", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates=updates,
            )
        if clear_confirm:
            cleared = replace(self.form, context={**self.form.context, PENDING_CONFIRM_KEY: None})
            return self._child(cleared)._settle_coverage(
                entry, dni_in_play(cleared.context, cleared.facts), extraction
            )
        return self._settle_coverage(
            entry, dni_in_play(self.form.context, self.form.facts), extraction
        )

    def _verifying_text(self) -> PolicyDecision:
        """Insurer slot: confirm inferred, unique name, ambiguous re-ask, or no."""
        text = self.form.text or ""
        extraction = self.form.extraction or self._extraction_for_gates()

        def _insurer_yes(value) -> PolicyDecision | None:
            entry = resolve_insurer(list(self.knowledge.coverage), str(value))
            if entry is None:
                return None
            return self._accept_insurer(entry, extraction, clear_confirm=True)

        confirmed = self._answer_inferred(
            "insurer",
            on_yes=_insurer_yes,
            forget="insurer",
            reask=AskSlot(slot="insurer", mode="open"),
            pending_question="obra_social",
        )
        if confirmed is not None:
            return confirmed

        if is_particular_reply(text):
            return self._settle_particular(
                dni_in_play(self.form.context, self.form.facts), extraction
            )
        if self.knowledge.coverage_unavailable:
            return _handoff("generic", "coverage unavailable")
        mention = None
        if self.form.proposal is not None:
            mention = (self.form.proposal.entities.insurer_mention or "").strip() or None
        needle = (mention or text).strip()
        dni = dni_in_play(self.form.context, self.form.facts)
        if not needle:
            return self._ask_insurer_open(dni=dni)
        match = match_insurer(list(self.knowledge.coverage), needle)
        if match is not None and match.entry is not None:
            return self._accept_insurer(match.entry, extraction)
        if match is not None and match.candidates:
            return self._ask_insurer_open(dni=dni, as_written=needle)
        return self._reject_insurer(needle, dni=dni)

    def _datos_text(self) -> PolicyDecision:
        """DNI slot: confirm inferred, parse digits, or re-ask."""
        text = self.form.text or ""
        sede_id = self.form.context.get("order_sede_id")
        confirmed = self._answer_inferred(
            "dni",
            on_yes=lambda value: self._accept_dni(sede_id, str(value)),
            forget="dni",
            reask=AskSlot(slot="dni", mode="open"),
            pending_question="dni",
        )
        if confirmed is not None:
            return confirmed
        dni = extract_dni(text)
        if dni is None:
            return self._retry_slot(
                pending_copy="¿Me pasás tu DNI?",
                reask=AskSlot(slot="dni", mode="open"),
                invalid_reask=AskSlot(slot="dni", mode="open", invalid=True),
                attempts_key="dni_attempts",
                max_key="dni",
                handoff_kind="dni_give_up",
                handoff_reason="dni not resolved after 2 attempts",
            )
        return self._accept_dni(sede_id, dni)

    def _accept_dni(self, sede_id, dni: str) -> PolicyDecision:
        """Write the DNI as stated and continue ``_after_dni``."""
        scratchpad = load_scratchpad(self.form.context)
        scratchpad.record("dni", dni, FactSource.STATED, correction=True)
        given = {
            "order_document_number": dni,
            "dni_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        merged = replace(
            self.form,
            context={**self.form.context, **given},
            facts=scratchpad,
        )
        self.request.slots.record("dni", dni, FactSource.STATED, correction=True)
        decision = self._child(merged)._after_dni(sede_id, dni)
        return replace(decision, context_updates={**given, **decision.context_updates})

    def _sede_text(self) -> PolicyDecision:
        """Sede slot: confirm inferred, resolve a name, or re-ask."""
        text = self.form.text or ""

        def _sede_yes(value) -> PolicyDecision | None:
            matched = self._sede(value)
            return self._accept_sede(matched) if matched is not None else None

        confirmed = self._answer_inferred(
            "sede",
            on_yes=_sede_yes,
            forget="sede",
            reask=self._ask_sede_open(),
            pending_question="sede",
        )
        if confirmed is not None:
            return confirmed
        sede = match_sede(text, self._sedes())
        if sede is None:
            open_ask = self._ask_sede_open()
            return self._retry_slot(
                pending_copy="¿En qué sede te atendés?",
                reask=open_ask,
                invalid_reask=self._ask_sede_open(invalid=True),
                attempts_key="sede_attempts",
                max_key="sede",
                handoff_kind="sede_give_up",
                handoff_reason="sede not resolved after 2 attempts",
            )
        return self._accept_sede(sede)

    def _accept_sede(self, sede: SedeConfig) -> PolicyDecision:
        """Write the sede as stated and continue ``_advance_flow``."""
        scratchpad = load_scratchpad(self.form.context)
        scratchpad.record("sede", sede.id, FactSource.STATED, correction=True)
        chosen = {
            "order_sede_id": sede.id,
            "sede_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        merged = replace(self.form, context={**self.form.context, **chosen}, facts=scratchpad)
        self.request.slots.record("sede_id", sede.id, FactSource.STATED, correction=True)
        decision = self._child(merged)._advance_flow()
        return replace(decision, context_updates={**chosen, **decision.context_updates})

    def _confirmation_text(self) -> PolicyDecision:
        """READY: yes enqueues the write, no asks what to correct."""
        text = self.form.text or ""
        context = self.form.context
        extraction = self.form.extraction
        q = normalize(text)
        if q in _CONFIRM_YES:
            sede_id = context.get("order_sede_id") or self.request.slots.value_of("sede_id")
            if sede_id is None:
                return _handoff(
                    "generic",
                    "no stored sede to write",
                    context_updates={"pending_question": None},
                )
            order_id = self.form.order_id
            synthetic = None
            if order_id is None:
                synthetic = self._synthetic_extraction_dump()
                if synthetic is None:
                    return _handoff(
                        "generic",
                        "no stored order to write",
                        context_updates={"pending_question": None},
                    )
            self.request.confirm = ConfirmStatus.YES
            self._status_for(ConversationState.WRITING)
            return PolicyDecision(
                acts=(Waiting(kind="writing"),),
                state_target=ConversationState.WRITING,
                effects=("enqueue_write",),
                context_updates={"pending_question": None, "order_sede_id": sede_id},
                synthetic_extraction=synthetic,
                order_validated_data=context.get("order_validated_data"),
            )
        if q in _CONFIRM_NO:
            return PolicyDecision(
                acts=(AskSlot(slot="correction", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates={"confirm_attempts": 0, "correct_attempts": 0},
            )
        moved = self.form.stated_now("sede")
        if moved is not None and moved != context.get("order_sede_id"):
            sede = self._sede(moved)
            if sede is not None:
                confirm = self._confirm_list(extraction, sede_name=sede.name)
                confirm = replace(confirm, note="sede_changed")
                return PolicyDecision(
                    acts=(confirm,),
                    state_target=ConversationState.READY,
                    context_updates={
                        "order_sede_id": sede.id,
                        "confirm_attempts": 0,
                        PENDING_CONFIRM_KEY: None,
                    },
                )
        return self._retry_slot(
            pending_copy="¿Confirmo el alta?",
            reask=self._confirm_list(extraction),
            invalid_reask=self._confirm_list(extraction, unclear=True),
            attempts_key="confirm_attempts",
            max_key="confirmar",
            handoff_kind="confirm_declined",
            handoff_reason="write confirmation unclear after 3 attempts",
            target=ConversationState.READY,
        )

    def _correccion_text(self) -> PolicyDecision:
        """Clear sede or DNI and re-enter the chain."""
        text = self.form.text or ""
        context = self.form.context
        field = match_correction(text)
        if field is None:
            return self._retry_slot(
                pending_copy="¿Qué querrías cambiar: la sede o el DNI?",
                reask=AskSlot(slot="correction", mode="open"),
                invalid_reask=AskSlot(slot="correction", mode="open", invalid=True),
                attempts_key="correct_attempts",
                max_key="corregir",
                handoff_kind="correction_give_up",
                handoff_reason="correction field not resolved after 3 attempts",
            )
        cleared = {"sede": "order_sede_id", "dni": "order_document_number"}[field]
        scratchpad = load_scratchpad(context)
        scratchpad.forget(field)
        dropped = {
            cleared: None,
            "correct_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        merged = replace(self.form, context={**context, **dropped}, facts=scratchpad)
        if field == "sede":
            self.request.slots.forget("sede_id")
        else:
            self.request.slots.forget("dni")
        self.request.confirm = ConfirmStatus.PENDING
        decision = self._child(merged)._advance_flow()
        return replace(decision, context_updates={**dropped, **decision.context_updates})

    # -- chain: sede → dni → confirm ------------------------------------------

    def _advance_flow(self, extraction: OrderExtraction | None = None) -> PolicyDecision:
        """Ask the next missing slot: practices → insurer → sede → DNI → confirm.

        ``estudio_sin_orden`` stops at the sede and closes as a walk-in
        (ADR 0060). It does not ask for a DNI or enqueue a LabWin write.
        """
        context = self.form.context
        scratchpad = self.form.facts
        self.request.merge_scratchpad(scratchpad)
        if context.get("order_sede_id") and self.request.slots.value_of("sede_id") is None:
            self.request.slots.record("sede_id", context["order_sede_id"], FactSource.STATED)
        if context.get("order_document_number") and self.request.slots.value_of("dni") is None:
            self.request.slots.record(
                "dni", context["order_document_number"], FactSource.FROM_ORDER
            )
        needed = self.request.compute_needed()
        if "practices" in needed:
            if self.request.kind == RequestKind.ORDER_PHOTO:
                return PolicyDecision(
                    acts=(InvitePhoto(),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"pending_question": "foto", "deviation_count": 0},
                )
            return PolicyDecision(
                acts=(AskSlot(slot="practices", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates={"pending_question": "practices", "deviation_count": 0},
            )
        if "insurer" in needed:
            return self._ask_insurer_slot(extraction)
        filled: dict = {}
        sede_id = context.get("order_sede_id") or self.request.slots.value_of("sede_id")
        if sede_id is None:
            remembered = self._remembered_sede(scratchpad)
            if remembered is not None:
                sede, source = remembered
                if source is FactSource.INFERRED:
                    return PolicyDecision(
                        acts=(
                            AskSlot(
                                slot="sede",
                                mode="confirm_inferred",
                                inferred_label=sede.name,
                            ),
                        ),
                        state_target=ConversationState.COLLECTING,
                        context_updates={
                            "pending_question": "sede",
                            "deviation_count": 0,
                            PENDING_CONFIRM_KEY: {"field": "sede", "value": sede.id},
                        },
                    )
                sede_id = sede.id
                filled["order_sede_id"] = sede.id
        if sede_id is None:
            return PolicyDecision(
                acts=(self._ask_sede_open(),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "sede",
                    "deviation_count": 0,
                    PENDING_CONFIRM_KEY: None,
                },
            )
        if self.request.kind == RequestKind.ESTUDIO_SIN_ORDEN:
            if self.request.slots.value_of("sede_id") is None:
                self.request.slots.record("sede_id", sede_id, FactSource.STATED)
            decision = self._walk_in_close(sede_id)
            return replace(decision, context_updates={**filled, **decision.context_updates})
        dni = dni_in_play(context, scratchpad)
        if dni is None:
            inferred = scratchpad.value_of("dni", FactSource.INFERRED)
            if inferred:
                last4 = dni_last4(str(inferred)) or "????"
                return PolicyDecision(
                    acts=(AskSlot(slot="dni", mode="confirm_inferred", inferred_label=last4),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={
                        "pending_question": "dni",
                        "order_sede_id": sede_id,
                        "deviation_count": 0,
                        PENDING_CONFIRM_KEY: {"field": "dni", "value": inferred},
                        **filled,
                    },
                )
            return PolicyDecision(
                acts=(AskSlot(slot="dni", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "dni",
                    "order_sede_id": sede_id,
                    "deviation_count": 0,
                    PENDING_CONFIRM_KEY: None,
                    **filled,
                },
            )
        decision = self._after_dni(sede_id, dni, extraction=extraction)
        return replace(decision, context_updates={**filled, **decision.context_updates})

    def _walk_in_close(self, sede_id) -> PolicyDecision:
        """Sin orden, sede known: tell them to come. No DNI, no confirm, no write."""
        sede = self._sede(sede_id)
        coverage = self.form.context.get("order_coverage") or {}
        self._status_for(ConversationState.DONE)
        return PolicyDecision(
            acts=(
                Closing(
                    sede_name=sede.name if sede else "(sede pendiente)",
                    coverage_name=self._confirm_insurer_label(),
                    conditions_text=coverage.get("conditions_text"),
                    requires_authorization=bool(coverage.get("requires_authorization")),
                    order_validity_days=coverage.get("order_validity_days"),
                    preparation=self.knowledge.preparation,
                    opening_hours=sede.opening_hours if sede else None,
                    walk_in=True,
                ),
            ),
            state_target=ConversationState.DONE,
            context_updates={
                "order_preparation": self.knowledge.preparation,
                "order_sede_id": sede_id,
                "pending_question": None,
                "pending_insurer_candidates": [],
                PENDING_CONFIRM_KEY: None,
                "sede_attempts": 0,
                "deviation_count": 0,
            },
        )

    def _after_dni(
        self,
        sede_id,
        dni: str,
        extraction: OrderExtraction | None = None,
    ) -> PolicyDecision:
        """With sede + DNI: confirm list if we can write, else a read-only closing."""
        sede = self._sede(sede_id)
        extraction = extraction if extraction is not None else self.form.extraction
        context_updates = {
            "order_preparation": self.knowledge.preparation,
            "order_sede_id": sede_id,
            "order_document_number": dni,
            "pending_question": None,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
            "order_photo_attempts": 0,
            "dni_attempts": 0,
            "sede_attempts": 0,
            "candidate_attempts": 0,
            "deviation_count": 0,
        }
        if self.knowledge.write_path_wired:
            self.request.confirm = ConfirmStatus.PENDING
            self._status_for(ConversationState.READY)
            return PolicyDecision(
                acts=(
                    self._confirm_list(extraction, sede_name=sede.name if sede else None, dni=dni),
                ),
                state_target=ConversationState.READY,
                context_updates={**context_updates, "pending_question": "confirmar"},
            )
        coverage = self.form.context.get("order_coverage") or {}
        return PolicyDecision(
            acts=(
                Closing(
                    sede_name=sede.name if sede else "(sede pendiente)",
                    coverage_name=self._confirm_insurer_label(),
                    conditions_text=coverage.get("conditions_text"),
                    requires_authorization=bool(coverage.get("requires_authorization")),
                    order_validity_days=coverage.get("order_validity_days"),
                    preparation=self.knowledge.preparation,
                    opening_hours=sede.opening_hours if sede else None,
                ),
            ),
            state_target=ConversationState.INICIO,
            context_updates=context_updates,
        )

    def _confirm_list(
        self,
        extraction: OrderExtraction | None,
        *,
        sede_name: str | None = None,
        dni: str | None = None,
        unclear: bool = False,
    ) -> ConfirmList:
        """Facts for the yes/no alta: practices, sede, insurer, DNI last 4."""
        names = tuple(
            practice.name.strip()
            for practice in (extraction.practices if extraction is not None else [])
            if practice.name
            and practice.name.strip()
            and not is_administrative_practice(practice.name, practice.abbreviation)
        )
        from_order = True
        unread = 0
        if extraction is not None:
            unread = int(extraction.unread_practice_count or 0)
        if not names:
            names = tuple(
                name
                for name in self.request.practices_list()
                if not is_administrative_practice(name)
            )
            from_order = self.request.kind != RequestKind.ESTUDIO_SIN_ORDEN
        if sede_name is None:
            sede = self._sede(
                self.form.context.get("order_sede_id") or self.request.slots.value_of("sede_id")
            )
            sede_name = sede.name if sede else None
        if dni is None:
            dni = dni_in_play(self.form.context, self.form.facts) or self.request.slots.value_of(
                "dni"
            )
        return ConfirmList(
            practices=names,
            sede=sede_name,
            dni_last4=dni_last4(dni),
            insurer=self._confirm_insurer_label(),
            unread_count=unread,
            unclear=unclear,
            from_order=from_order,
        )

    def _confirm_insurer_label(self) -> str | None:
        """Settled coverage name for the alta confirm, or 'particular'."""
        if self.request.is_particular():
            return "particular"
        coverage = self.form.context.get("order_coverage") or {}
        name = str(coverage.get("name") or "").strip()
        if name and name.upper() != "PARTICULAR":
            return name
        slot = self.request.slots.value_of("coverage")
        if slot:
            return str(slot).strip() or None
        return None
