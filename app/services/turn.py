"""Turn policy: proposal + paper → acts. No I/O, no model.

``decide()`` is the only chooser this turn. Coverage rows, gate tables and
tenant sedes arrive already fetched. The interpreter may have *read* the
message; it does not pick the act. Compose writes the WhatsApp line from
the ``ReplyBrief`` this module emits.

Paper types live in ``turn_types``. Parsers in ``turn_parse``.
Mixins: ``turn_faq``, ``turn_slots``, ``turn_coverage``.
"""

from __future__ import annotations

from dataclasses import replace

from app.domain.acts import (
    AckPhoto,
    AnswerFaq,
    AskSlot,
    Closing,
    ConfirmList,
    Handoff,
    InvitePhoto,
    Refuse,
    Waiting,
)
from app.domain.conversation import ConversationState
from app.domain.request import (
    ConfirmStatus,
    RequestForm,
    RequestKind,
    RequestStatus,
    request_from_scratchpad,
)
from app.domain.scratchpad import (
    FactSource,
    Scratchpad,
)
from app.domain.tenant import Sede as SedeConfig
from app.domain.turn import TurnIntent, TurnProposal
from app.services.brief import build_reply_brief
from app.services.opening_hours import present_opening_hours
from app.services.order_intent import detect_order_negation
from app.services.security import detect_injection
from app.services.turn_coverage import _CoverageMixin
from app.services.turn_faq import _FaqMixin
from app.services.turn_parse import (
    PENDING_CONFIRM_KEY,
    dni_in_play,
    extract_dni,
    extraction_needs_retake,
    is_particular_reply,
    match_sede,
    particular_price_asked,
)
from app.services.turn_slots import _SlotsMixin
from app.services.turn_types import Gates, Knowledge, PolicyDecision, TurnForm, _handoff
from app.services.validators import claimed_practice_names

__all__ = [
    "DECLARED_POLICY_ACTS",
    "Gates",
    "Knowledge",
    "PolicyDecision",
    "TurnForm",
    "decide",
    "extract_dni",
    "extraction_needs_retake",
    "match_sede",
]

LLM_STATES = frozenset({ConversationState.INICIO, ConversationState.DONE})


# Acts ``decide()`` may emit per status. ``assert_acts_declared`` checks this
# against ``ALLOWED_ACTS`` at boot.
DECLARED_POLICY_ACTS: dict[ConversationState, frozenset[type]] = {
    ConversationState.INICIO: frozenset(
        {AnswerFaq, AskSlot, ConfirmList, InvitePhoto, AckPhoto, Handoff, Refuse, Closing}
    ),
    ConversationState.COLLECTING: frozenset(
        {AnswerFaq, AskSlot, ConfirmList, InvitePhoto, AckPhoto, Handoff, Refuse, Closing}
    ),
    ConversationState.EXTRACTING: frozenset(
        {Waiting, AckPhoto, InvitePhoto, AskSlot, AnswerFaq, ConfirmList, Closing, Handoff, Refuse}
    ),
    ConversationState.READY: frozenset(
        {ConfirmList, AskSlot, Waiting, AckPhoto, AnswerFaq, Handoff, Refuse, InvitePhoto}
    ),
    ConversationState.WRITING: frozenset({Waiting, Closing, AckPhoto, Handoff, Refuse}),
    ConversationState.DONE: frozenset(
        {AnswerFaq, InvitePhoto, AckPhoto, AskSlot, ConfirmList, Closing, Handoff, Refuse}
    ),
}


def decide(
    proposal: TurnProposal | None,
    form_or_context: TurnForm,
    knowledge: Knowledge,
    gates: Gates,
) -> PolicyDecision:
    """Pure policy. Unexpected exceptions become a generic handoff."""
    form = form_or_context
    if proposal is not None:
        form = replace(form, proposal=proposal)
    try:
        decision = _Decide(form, knowledge, gates).run()
        if decision.request is None:
            decision.request = form.request
    except Exception as exc:  # noqa: BLE001 — fail closed
        decision = _handoff("generic", f"decide failed: {exc}")
    decision.brief = build_reply_brief(
        decision.acts,
        patient_text=form.text,
        particular_asked=particular_price_asked(form.text, form.proposal),
        first_touch=form.first_touch,
    )
    return decision


class _Decide(_FaqMixin, _SlotsMixin, _CoverageMixin):
    """One turn of policy. ``run`` dispatches on message type and FSM state."""

    def __init__(self, form: TurnForm, knowledge: Knowledge, gates: Gates):
        self.form = form
        self.knowledge = knowledge
        self.gates = gates
        self.request = form.request if form.request is not None else RequestForm()
        if self.request.kind is not None:
            self.request.merge_scratchpad(form.facts)

    def _stamp(self, decision: PolicyDecision) -> PolicyDecision:
        """Attach the open request (and its status) to every returned decision."""
        if decision.derive and self.request.kind is not None:
            self.request.status = RequestStatus.HUMAN
        elif decision.state_target is not None:
            self._status_for(decision.state_target)
        if self.request.kind is not None:
            self.request.compute_needed()
        decision.request = self.request
        return decision

    def _status_for(self, state: ConversationState) -> None:
        """Mirror conversation state onto the request row."""
        mapping = {
            ConversationState.COLLECTING: RequestStatus.COLLECTING,
            ConversationState.EXTRACTING: RequestStatus.EXTRACTING,
            ConversationState.READY: RequestStatus.READY,
            ConversationState.WRITING: RequestStatus.WRITING,
            ConversationState.DONE: RequestStatus.DONE,
            ConversationState.INICIO: RequestStatus.NONE,
        }
        if state in mapping and self.request.kind is not None:
            self.request.status = mapping[state]

    def _child(self, form: TurnForm) -> _Decide:
        """Continue this turn with an updated form, same paper."""
        merged = replace(form, request=self.request)
        child = _Decide(merged, self.knowledge, self.gates)
        child.request = self.request
        return child

    def _skip_doctor(self) -> bool:
        """Sin-orden has no referring doctor to gate."""
        return self.request.kind == RequestKind.ESTUDIO_SIN_ORDEN

    def _skip_photo_order(self) -> bool:
        """No scanned order to require: sin-orden or particular."""
        return self.request.kind == RequestKind.ESTUDIO_SIN_ORDEN or self.request.is_particular()

    def run(self) -> PolicyDecision:
        """Dispatch: outbox synthetics, image, injection, then state."""
        kind = self.form.message_type
        if kind == "extraction_outcome":
            return self._stamp(self._extraction_outcome())
        if kind == "write_outcome":
            return self._stamp(self._write_outcome())
        if kind == "image":
            return self._stamp(self._image())
        if kind != "text" or not self.form.text:
            return self._stamp(PolicyDecision(acts=(Refuse(kind="unsupported"),)))
        injected = detect_injection(self.form.text)
        if injected:
            return self._stamp(PolicyDecision(acts=(Refuse(kind="injection"),)))
        state = self.form.state
        if state == ConversationState.EXTRACTING:
            # Photo already acked. Do not compose a Waiting line: it races the
            # extraction outcome on the outbox and can land after a derive
            # (ADR 0047).
            return self._stamp(PolicyDecision(acts=()))
        if state == ConversationState.WRITING:
            # Same hold as EXTRACTING (ADR 0047).
            return self._stamp(PolicyDecision(acts=()))
        if state == ConversationState.READY:
            return self._stamp(self._confirmation_text())
        if state == ConversationState.COLLECTING:
            return self._stamp(self._collecting_text())
        return self._stamp(self._general_text())

    # -- image / outbox -------------------------------------------------------

    def _image(self) -> PolicyDecision:
        """Ack a photo: enqueue extraction, or refuse if vision is unwired."""
        if self.form.state == ConversationState.EXTRACTING:
            return PolicyDecision(acts=(AckPhoto(),))
        if self.form.media_id and self.knowledge.extraction_wired:
            if self.request.kind is None:
                self.request = request_from_scratchpad(
                    self.form.facts,
                    kind=RequestKind.ORDER_PHOTO,
                    status=RequestStatus.EXTRACTING,
                )
            else:
                self.request.kind = RequestKind.ORDER_PHOTO
                self.request.merge_scratchpad(self.form.facts)
                self._status_for(ConversationState.EXTRACTING)
            return PolicyDecision(
                acts=(AckPhoto(),),
                state_target=ConversationState.EXTRACTING,
                effects=("enqueue_extract",),
                context_updates={
                    "pending_insurer_candidates": [],
                    "pending_question": None,
                    PENDING_CONFIRM_KEY: None,
                },
            )
        return PolicyDecision(acts=(Refuse(kind="unprocessable_image"),))

    def _write_outcome(self) -> PolicyDecision:
        """Closing after LabWin (or dry-run) finished. Failed write → handoff."""
        ctx = self.form.context
        if self.form.write_ok is False:
            return _handoff("write_failed", "labwin create order failed")
        sede = self._sede(ctx.get("order_sede_id") or self.request.slots.value_of("sede_id"))
        coverage = ctx.get("order_coverage") or {}
        self.request.confirm = ConfirmStatus.YES
        self._status_for(ConversationState.DONE)
        return PolicyDecision(
            acts=(
                Closing(
                    sede_name=sede.name if sede else "(sede pendiente)",
                    protocol_number=self.form.protocol_number,
                    coverage_name=self._confirm_insurer_label(),
                    conditions_text=coverage.get("conditions_text"),
                    requires_authorization=bool(coverage.get("requires_authorization")),
                    order_validity_days=coverage.get("order_validity_days"),
                    preparation=ctx.get("order_preparation") or self.knowledge.preparation,
                    opening_hours=sede.opening_hours if sede else None,
                ),
            ),
            state_target=ConversationState.DONE,
        )

    def _extraction_outcome(self) -> PolicyDecision:
        """Vision result: retake, handoff, or route a readable order."""
        extraction = self.form.extraction
        if extraction is None:
            return _handoff(
                "pipeline_failure", "replay: no extraction data recovered for this photo"
            )
        if extraction_needs_retake(extraction):
            retake = InvitePhoto(retake=True)
            return self._retry_slot(
                pending_copy="¿Me mandás de nuevo la orden?",
                reask=retake,
                invalid_reask=retake,
                attempts_key="order_photo_attempts",
                max_key="foto",
                handoff_kind="unreadable_photo",
                handoff_reason="order photo unreadable after 2 attempts",
                skip_faq=True,
            )
        return self._route_read_order(extraction)

    # -- general chat ---------------------------------------------------------

    def _general_text(self) -> PolicyDecision:
        """INICIO/DONE: FAQ, invite photo, open sin-orden, or general chat."""
        text = self.form.text or ""
        state = self.form.state
        proposal = self.form.proposal
        no_order_hint = proposal is not None and proposal.entities.has_order is False
        stay = (
            ConversationState.DONE if state == ConversationState.DONE else ConversationState.INICIO
        )
        # Named study + hours/weekday → hours FAQ, stay INICIO (not a pedido).
        if state in (ConversationState.INICIO, ConversationState.DONE) and self._hours_with_study():
            if self.knowledge.tenant is None:
                return _handoff("generic", "llm or tenant config not available")
            return PolicyDecision(acts=(self._hours_faq(),), state_target=stay)
        named = self._practices_named_this_turn()
        wants_sin_orden = detect_order_negation(text) or (
            proposal is not None
            and (
                proposal.intent == TurnIntent.ESTUDIO_SIN_ORDEN
                or (proposal.entities.has_order is False and bool(named))
            )
        )
        if (
            state
            in (ConversationState.INICIO, ConversationState.DONE, ConversationState.COLLECTING)
            and wants_sin_orden
            and not self._answering_pending_slot()
        ):
            return self._open_sin_orden()
        if state in (ConversationState.INICIO, ConversationState.DONE):
            wants_photo = (
                proposal is not None
                and proposal.intent == TurnIntent.ORDER_PHOTO
                and not no_order_hint
                and not detect_order_negation(text)
            )
            if wants_photo:
                self.request = request_from_scratchpad(
                    self.form.facts,
                    kind=RequestKind.ORDER_PHOTO,
                    status=RequestStatus.COLLECTING,
                )
                return PolicyDecision(
                    acts=(InvitePhoto(),),
                    state_target=ConversationState.COLLECTING,
                )
        if state not in LLM_STATES and state != ConversationState.COLLECTING:
            return _handoff("generic", f"unexpected state {state}")
        if self.knowledge.tenant is None:
            return _handoff("generic", "llm or tenant config not available")
        return self._answer_in_general(no_order_hint=no_order_hint)

    def _open_sin_orden(self) -> PolicyDecision:
        """Open an ESTUDIO_SIN_ORDEN request and enter the slot chain."""
        self.request = request_from_scratchpad(
            self.form.facts,
            kind=RequestKind.ESTUDIO_SIN_ORDEN,
            status=RequestStatus.COLLECTING,
        )
        names = claimed_practice_names(self.request.practices_list())
        this_turn = self._practices_named_this_turn()
        if this_turn:
            names = this_turn
        blocked = self._match_named_practices(names)
        if blocked is not None:
            return blocked
        particular = self.form.facts.value_of("particular", FactSource.STATED) is True
        if self.form.proposal is not None and self.form.proposal.entities.particular is True:
            particular = True
        if particular or is_particular_reply(self.form.text or ""):
            return self._settle_particular(dni_in_play(self.form.context, self.form.facts), None)
        return self._advance_flow()

    def _answer_in_general(self, *, no_order_hint: bool) -> PolicyDecision:
        """FAQ / out-of-scope / general from interpreter intent. No pedido."""
        proposal = self.form.proposal
        intent = proposal.intent if proposal is not None else None
        stay = (
            ConversationState.DONE
            if self.form.state == ConversationState.DONE
            else ConversationState.INICIO
        )
        if intent == TurnIntent.HUMAN:
            return _handoff("generic", "llm intent pedir_humano")
        if intent == TurnIntent.OUT_OF_SCOPE:
            return PolicyDecision(acts=(Refuse(kind="out_of_scope"),), state_target=stay)
        if intent == TurnIntent.FAQ_HOURS or self._hours_with_study():
            return PolicyDecision(acts=(self._hours_faq(),), state_target=stay)
        if intent == TurnIntent.FAQ_COVERAGE:
            return self._policy_for_coverage_faq(stay)
        if intent == TurnIntent.FAQ_PREP:
            return PolicyDecision(acts=(self._prep_faq(),), state_target=stay)
        payload: dict = {
            "patient_text": self.form.text,
            "no_order_hint": no_order_hint,
        }
        named = self._practices_named_this_turn()
        if named:
            blocked = self._match_named_practices(named)
            if blocked is not None:
                return blocked
            catalog = self._matched_practice_labels(named)
            if catalog:
                payload["matched_practices"] = catalog
        return PolicyDecision(
            acts=(AnswerFaq(kind="general", payload=payload),),
            state_target=stay,
        )

    def _answering_pending_slot(self) -> bool:
        """A slot question is on the table. "No tengo orden" then only fills
        ``has_order``; it does not open a new sin-orden request."""
        return bool(self.form.context.get("pending_question"))

    # -- tenant helpers -------------------------------------------------------

    def _sedes(self) -> list[SedeConfig]:
        """Tenant branches, or empty."""
        tenant = self.knowledge.tenant
        return list(tenant.sedes) if tenant else []

    def _sede(self, sede_id) -> SedeConfig | None:
        """One branch by id, or None."""
        tenant = self.knowledge.tenant
        return tenant.get_sede(sede_id) if tenant and sede_id else None

    def _sedes_names(self) -> str:
        """Comma-separated branch names for ask-slot copy."""
        return ", ".join(s.name for s in self._sedes())

    def _sede_sheet(self) -> str:
        """Curated name / address / hours per branch. Empty fields omitted."""
        blocks: list[str] = []
        for sede in self._sedes():
            lines = [sede.name]
            address = (sede.address or "").strip()
            hours = present_opening_hours((sede.opening_hours or "").strip())
            if address:
                lines.append(address)
            if hours:
                lines.append(hours)
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _ask_sede_open(self, *, invalid: bool = False) -> AskSlot:
        """Open sede question; the sheet is appended by render(), not compose."""
        return AskSlot(
            slot="sede",
            mode="open",
            invalid=invalid,
            sede_sheet=self._sede_sheet() or None,
        )

    def _remembered_sede(self, scratchpad: Scratchpad) -> tuple[SedeConfig, FactSource] | None:
        """Sede already on the paper, with how strongly it was said."""
        fact = scratchpad.get("sede")
        if fact is None:
            return None
        sede = self._sede(fact.value)
        return (sede, fact.source) if sede is not None else None
