"""Inbound message pipeline: dedupe → decide (FSM + LLM) → reply.

Two transactions per message (ADR 0005):

- Tx1 persists the inbound exactly once (dedupe + advisory lock, unchanged
  from F0) and snapshots the conversation state + recent history + context.
  It commits before any slow work, so the message survives whatever happens next.
- The decision runs outside any transaction: it may include an LLM call that
  takes seconds, and neither the advisory lock nor a DB connection may be
  held that long.
- Tx2 re-acquires the lock, re-reads the state (an operator may have taken
  control while the model was thinking — in that case the drafted reply is
  discarded and the agent stays silent), then applies the validated state
  transition and enqueues the reply in the same transaction (F0 invariant).

Order photos (F2) add a second beat: the ack goes out in Tx2, then the
extraction pipeline runs (download → bucket → vision, ~10s) and its outcome
(coverage report, disambiguation question, retake request or handoff) is
applied in Tx3 with the same state re-check. Known gap, accepted for F2: if
the process dies between the ack and Tx3 the patient got the ack without the
outcome — in F3 the pipeline moves behind the durable outbox.

Structural guarantee: every accepted message produces either a reply or a
derivation-with-reply. Any failure while deciding — LLMError,
KnowledgeUnavailable, ExtractionError, anything — degrades to
DERIVADO_HUMANO with a fixed message; no input leaves a patient without an
answer (F1 exit criterion).

The LLM proposes, this service disposes: intents, insurer mentions and the
raw extraction coming back from the models are inputs to deterministic code;
coverage conditions are quoted verbatim from the sheet, appended by code,
never rewritten.
"""

import uuid
from dataclasses import dataclass, field

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.conversation import ConversationState, can_transition
from app.domain.order import OrderExtraction
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation
from app.prompts.consulta_general import build_system_prompt
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.tenants import TenantRepository
from app.services.coverage import InsurerMatch, match_insurer
from app.services.handoff import derive_to_human, enqueue_reply
from app.services.security import SECURITY_REPLY, detect_injection

log = structlog.get_logger(__name__)

HUMAN_STATES = frozenset(
    {ConversationState.DERIVADO_HUMANO, ConversationState.CONTROLADO_POR_HUMANO}
)
# States where a text message enters the general-query LLM loop.
LLM_STATES = frozenset(
    {ConversationState.INICIO, ConversationState.CONSULTA_GENERAL, ConversationState.CONFIRMADA}
)

# How many unreadable / not-an-order photos before handing off to a human.
MAX_ORDER_PHOTO_ATTEMPTS = 2

# Patient-facing copy is rioplatense Spanish.
IMAGE_REPLY = (
    "¡Gracias por la imagen! No la pude procesar en este momento. "
    "Si tenés una consulta, escribime por acá."
)
UNSUPPORTED_REPLY = (
    "Por ahora solo puedo leer mensajes de texto. Contame por escrito en qué te puedo "
    "ayudar y te respondo enseguida."
)
ORDER_ACK_REPLY = (
    "¡Gracias! Ya recibí tu orden y la estoy leyendo. Dame unos segundos…"
)
ORDER_RESEND_REPLY = (
    "No pude leer bien la orden en esa foto. ¿Me la mandás de nuevo? "
    "Sacala con buena luz, de frente y que se lea completa."
)
ORDER_UNREADABLE_REPLY = (
    "Tampoco pude leerla esta vez. No te hagas problema: ya le pasé tu caso a una "
    "persona del laboratorio que te va a ayudar con el alta."
)
ORDER_PIPELINE_FAILURE_REPLY = (
    "Tuve un problema técnico para leer tu orden. Ya le avisé a una persona del "
    "laboratorio para que te ayude por acá."
)
CANDIDATE_UNRESOLVED_REPLY = (
    "No logré identificar tu cobertura con esa respuesta. Prefiero que lo confirme una "
    "persona: ya derivo tu caso al laboratorio y te contactan por acá."
)
HANDOFF_INTAKE_NOTICE = "Una persona del laboratorio te va a contactar para completar el alta."
HANDOFF_CHECK_NOTICE = "Una persona del laboratorio te va a contactar para verificarlo."


@dataclass(frozen=True)
class _Decision:
    """What a transaction must apply for one inbound message (or for the
    outcome of the extraction pipeline)."""

    reply_body: str | None  # when derive=True, None falls back to the fixed handoff copy
    target_state: ConversationState | None = None  # None = keep current state
    derive: bool = False
    reason: str = ""
    # Merged into conversations.context in the same transaction.
    context_updates: dict = field(default_factory=dict)


def _extraction_summary(extraction: OrderExtraction) -> dict:
    """The few fields the coverage report needs, in JSON-able form (it is also
    stored in context while a disambiguation question is pending)."""
    return {
        "patient_full_name": extraction.patient_full_name,
        "document_number": extraction.document_number,
        "practices": [p.name for p in extraction.practices],
    }


def _order_lines(summary: dict) -> list[str]:
    lines = ["Leí tu orden:"]
    patient = summary.get("patient_full_name")
    document = summary.get("document_number")
    if patient:
        lines.append(f"• Paciente: {patient}" + (f" (DNI {document})" if document else ""))
    elif document:
        lines.append(f"• Documento: {document}")
    practices = summary.get("practices") or []
    if practices:
        shown = practices[:6]
        suffix = f" y {len(practices) - 6} más" if len(practices) > 6 else ""
        lines.append(f"• Prácticas: {', '.join(shown)}{suffix}")
    return lines


def _coverage_report(summary: dict, entry) -> str:
    """The order read back to the patient + the sheet's curated conditions,
    verbatim (CLAUDE.md §2.4). Authorization/validity lines are structured
    sheet data formatted by code — never rephrased by the LLM either."""
    lines = _order_lines(summary)
    lines.append(f"• Cobertura: {entry.name}")
    body = "\n".join(lines)
    if entry.conditions_text:
        body += f"\n\n{entry.conditions_text}"
    extras = []
    if entry.requires_authorization:
        extras.append("Requiere autorización previa.")
    if entry.order_validity_days:
        extras.append(f"Vigencia de la orden: {entry.order_validity_days} días.")
    if extras:
        body += "\n\n" + "\n".join(extras)
    return f"{body}\n\n{HANDOFF_INTAKE_NOTICE}"


def _candidate_question(insurer_as_written: str, candidates) -> str:
    lines = [f'Tu orden dice "{insurer_as_written}". ¿Cuál de estas es tu cobertura?']
    lines += [f"• {entry.name}" for entry in candidates]
    lines.append("Respondeme con el nombre tal como figura en tu credencial.")
    return "\n".join(lines)


class InboundService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        llm=None,
        knowledge=None,
        tenants_by_slug: dict[str, TenantConfig] | None = None,
        history_limit: int = 20,
        extraction=None,
    ):
        self._sessionmaker = sessionmaker
        self._llm = llm
        self._knowledge = knowledge
        self._tenants_by_slug = tenants_by_slug or {}
        self._history_limit = history_limit
        self._extraction = extraction

    async def handle(self, message: InboundMessage) -> bool:
        """Process one inbound message. Returns True if it was accepted, False
        if it was a duplicate or could not be attributed to a tenant."""
        logger = log.bind(wa_message_id=message.wa_message_id, wa_phone=message.from_phone)

        # Tx1 — persist exactly once, snapshot state + history + context.
        async with self._sessionmaker() as session, session.begin():
            tenant = await TenantRepository(session).get_by_wa_phone_number_id(
                message.phone_number_id
            )
            if tenant is None:
                logger.warning("inbound.unknown_tenant", phone_number_id=message.phone_number_id)
                return False
            tenant_slug = tenant.slug

            conversations = ConversationRepository(session)
            conversation = await conversations.get_or_create(tenant.id, message.from_phone)
            await conversations.acquire_lock(conversation.id)
            conversation_id = conversation.id
            logger = logger.bind(conversation_id=str(conversation_id))

            inserted = await MessageRepository(session).insert_inbound_deduped(
                conversation_id=conversation_id,
                wa_message_id=message.wa_message_id,
                type=message.type,
                content=message.text,
                media_ref=message.media_id,
            )
            if inserted is None:
                logger.info("inbound.duplicate_ignored")
                return False

            state = ConversationState(conversation.state)
            context = dict(conversation.context or {})
            history = await MessageRepository(session).recent_history(
                conversation_id, limit=self._history_limit, exclude_message_id=inserted
            )

        logger.info("inbound.accepted", type=message.type, state=state.value)

        # A human owns this conversation: persist (done) and stay silent.
        if state in HUMAN_STATES:
            logger.info("inbound.silenced", state=state.value)
            return True

        decision = await self._decide(message, state, history, context, tenant_slug,
                                      conversation_id)

        # Tx2 — re-check state under the lock, transition + enqueue atomically.
        applied = await self._apply_decision(conversation_id, decision, logger)
        if not applied:
            return True

        # Order photo, second beat: the ack is already queued; now the
        # extraction runs and its outcome is applied in Tx3 with the same
        # re-check. Awaited (not a loose task) so the work outlives nothing.
        if (
            message.type == "image"
            and message.media_id
            and self._extraction is not None
            and not decision.derive
        ):
            await self._process_order_image(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                wa_message_id=message.wa_message_id,
                media_id=message.media_id,
                context=context,
                logger=logger,
            )
        return True

    async def _apply_decision(
        self, conversation_id: uuid.UUID, decision: _Decision, logger
    ) -> bool:
        """The transactional half of the pipeline (Tx2, and Tx3 for the
        extraction outcome): re-read state under the advisory lock, discard the
        reply if an operator intervened, otherwise apply context updates +
        transition + enqueue atomically. Returns False when discarded."""
        async with self._sessionmaker() as session, session.begin():
            await ConversationRepository(session).acquire_lock(conversation_id)
            conversation = await session.get(Conversation, conversation_id)
            current = ConversationState(conversation.state)
            if current in HUMAN_STATES:
                # An operator intervened while we were deciding.
                logger.info("inbound.reply_discarded", state=current.value)
                return False

            if decision.context_updates:
                merged = dict(conversation.context or {})
                merged.update(decision.context_updates)
                conversation.context = merged

            if decision.derive:
                if decision.reply_body is not None:
                    # The decision carries its own copy (e.g. the coverage
                    # report already says a human takes over): enqueue it and
                    # derive without the fixed handoff notice.
                    await enqueue_reply(session, conversation, decision.reply_body)
                    await derive_to_human(session, conversation, reason=decision.reason,
                                          notify=False)
                else:
                    await derive_to_human(session, conversation, reason=decision.reason)
            else:
                if decision.target_state is not None and decision.target_state != current:
                    if can_transition(current, decision.target_state):
                        await ConversationRepository(session).set_state(
                            conversation, decision.target_state.value
                        )
                    else:  # pragma: no cover - all current routes are valid
                        logger.warning(
                            "inbound.invalid_transition",
                            from_state=current.value,
                            to_state=decision.target_state.value,
                        )
                if decision.reply_body is not None:
                    await enqueue_reply(session, conversation, decision.reply_body)
            logger.info(
                "inbound.replied", derived=decision.derive,
                state=decision.target_state.value if decision.target_state else current.value,
            )
        return True

    async def _decide(
        self,
        message: InboundMessage,
        state: ConversationState,
        history: list[dict],
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> _Decision:
        """Route by message type and state. Never raises: any failure becomes
        a derivation so the patient always gets an answer."""
        if message.type == "image":
            if message.media_id and self._extraction is not None:
                # First beat: ack now, extraction outcome in Tx3. Any pending
                # disambiguation is superseded by the new photo.
                return _Decision(
                    reply_body=ORDER_ACK_REPLY,
                    target_state=ConversationState.EXTRAYENDO,
                    context_updates={"pending_insurer_candidates": []},
                )
            # Media pipeline not configured (e.g. local without a bucket).
            return _Decision(reply_body=IMAGE_REPLY)
        if message.type != "text" or not message.text:
            return _Decision(reply_body=UNSUPPORTED_REPLY)
        injected = detect_injection(message.text)
        if injected:
            # Prompt-injection attempt: answer a fixed refusal without ever
            # calling the LLM, and never escalate (ADR 0008). The model cannot
            # reach patient data anyway; the refusal keeps the reply
            # deterministic and the attacker unconfirmed.
            log.warning("security.injection_detected", category=injected)
            return _Decision(reply_body=SECURITY_REPLY)
        if state == ConversationState.VERIFICANDO_COBERTURA:
            return await self._decide_disambiguation(message.text, context)
        if state not in LLM_STATES:
            # Later mid-order states arrive in F3; be safe, hand off.
            return _Decision(reply_body=None, derive=True, reason=f"unexpected state {state}")
        return await self._decide_text(message.text, history, tenant_slug, conversation_id)

    async def _decide_disambiguation(self, text: str, context: dict) -> _Decision:
        """The patient answered the candidate question. The reply is matched
        against *those* candidates only — deterministic code decides, never
        the model, and never the whole sheet."""
        names = context.get("pending_insurer_candidates") or []
        summary = context.get("pending_extraction") or {}
        try:
            entries = await self._knowledge.list_coverage() if self._knowledge else []
        except Exception as exc:  # noqa: BLE001 — Sheets down with expired cache
            return _Decision(reply_body=None, derive=True,
                             reason=f"coverage unavailable during disambiguation: {exc}")
        candidates = [e for e in entries if e.name in names]
        if not candidates:
            return _Decision(reply_body=None, derive=True,
                             reason="disambiguation without pending candidates")
        match = match_insurer(candidates, text)
        if match is not None and match.entry is not None:
            return _Decision(
                reply_body=_coverage_report(summary, match.entry),
                derive=True,
                reason="coverage confirmed after disambiguation",
                context_updates={"pending_insurer_candidates": [],
                                 "pending_extraction": None},
            )
        return _Decision(
            reply_body=CANDIDATE_UNRESOLVED_REPLY,
            derive=True,
            reason="candidate not resolved by patient reply",
            context_updates={"pending_insurer_candidates": [], "pending_extraction": None},
        )

    async def _process_order_image(
        self,
        *,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        wa_message_id: str,
        media_id: str,
        context: dict,
        logger,
    ) -> None:
        """Second beat of the order-photo flow: run the pipeline, match the
        extracted insurer against the coverage sheet, apply the outcome in
        Tx3. Never raises — any failure derives with a fixed message."""
        try:
            result = await self._extraction.process_image(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                wa_message_id=wa_message_id,
                media_id=media_id,
            )
            match = await self._match_extracted_insurer(result.extraction)
            decision = self._decide_extraction_outcome(result.extraction, match, context)
        except Exception as exc:  # noqa: BLE001 — universal safety net (CLAUDE.md §2.3)
            logger.warning("extraction.failed", error=str(exc))
            decision = _Decision(
                reply_body=ORDER_PIPELINE_FAILURE_REPLY,
                derive=True,
                reason=f"order pipeline failed: {exc}",
            )
        await self._apply_decision(conversation_id, decision, logger)

    async def _match_extracted_insurer(self, extraction: OrderExtraction) -> InsurerMatch | None:
        """Match the verbatim insurer text against the coverage sheet. None
        when there is nothing to match (not an order, no insurer stated)."""
        insurer = (extraction.insurer_name or "").strip()
        if not extraction.is_medical_order or not insurer:
            return None
        if self._knowledge is None:
            raise RuntimeError("knowledge provider not configured")
        entries = await self._knowledge.list_coverage()
        return match_insurer(entries, insurer)

    def _decide_extraction_outcome(
        self,
        extraction: OrderExtraction,
        match: InsurerMatch | None,
        context: dict,
    ) -> _Decision:
        """Pure routing of the extraction result: coverage report, candidate
        question, retake request or handoff. All patient-facing copy is fixed
        or quoted verbatim from the sheet."""
        illegible_key = any(
            f in extraction.illegible_fields for f in ("document_number", "insurer_name")
        )
        unreadable = (
            not extraction.is_medical_order
            or illegible_key
            or (not extraction.document_number and not extraction.patient_full_name)
        )
        if unreadable:
            attempts = int(context.get("order_photo_attempts", 0)) + 1
            if attempts < MAX_ORDER_PHOTO_ATTEMPTS:
                return _Decision(
                    reply_body=ORDER_RESEND_REPLY,
                    target_state=ConversationState.CONSULTA_GENERAL,
                    context_updates={"order_photo_attempts": attempts},
                )
            return _Decision(
                reply_body=ORDER_UNREADABLE_REPLY,
                derive=True,
                reason="order photo unreadable after 2 attempts",
                context_updates={"order_photo_attempts": 0},
            )

        summary = _extraction_summary(extraction)
        settled = {"order_photo_attempts": 0}
        insurer = (extraction.insurer_name or "").strip()
        if not insurer:
            body = "\n".join(_order_lines(summary))
            return _Decision(
                reply_body=(
                    f"{body}\n\nNo figura obra social o prepaga en la orden. "
                    f"{HANDOFF_INTAKE_NOTICE}"
                ),
                derive=True,
                reason="order without insurer",
                context_updates=settled,
            )
        if match is not None and match.entry is not None:
            return _Decision(
                reply_body=_coverage_report(summary, match.entry),
                derive=True,
                reason="coverage informed",
                context_updates=settled,
            )
        if match is not None and match.candidates:
            return _Decision(
                reply_body=_candidate_question(insurer, match.candidates),
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    **settled,
                    "pending_insurer_candidates": [e.name for e in match.candidates],
                    "pending_extraction": summary,
                },
            )
        return _Decision(
            reply_body=(
                f'Tu orden indica "{insurer}", pero no la tengo registrada entre las '
                f"coberturas que trabajamos. {HANDOFF_CHECK_NOTICE}"
            ),
            derive=True,
            reason="insurer not found in coverage sheet",
            context_updates=settled,
        )

    async def _decide_text(
        self,
        text: str,
        history: list[dict],
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> _Decision:
        try:
            tenant_config = self._tenants_by_slug.get(tenant_slug)
            if self._llm is None or tenant_config is None:
                return _Decision(
                    reply_body=None,
                    derive=True,
                    reason="llm or tenant config not available",
                )

            insurer_names = None
            if self._knowledge is not None:
                # KnowledgeUnavailable propagates to the except: never invent.
                insurer_names = await self._knowledge.list_insurers()

            system = build_system_prompt(tenant_config, insurer_names)
            proposal = await self._llm.converse(
                system,
                history,
                text,
                conversation_id=str(conversation_id),
                tenant_id=tenant_config.id,
            )

            # The LLM proposes; from here on deterministic code disposes.
            if proposal.intent == "pedir_humano":
                return _Decision(reply_body=None, derive=True, reason="llm intent pedir_humano")

            body = proposal.reply_text
            if proposal.insurer_mention and self._knowledge is not None:
                entry = await self._knowledge.get_coverage(proposal.insurer_mention)
                if entry is not None and entry.conditions_text:
                    # Curated content, quoted verbatim — appended by code.
                    body = f"{proposal.reply_text}\n\n{entry.conditions_text}"
            return _Decision(reply_body=body, target_state=ConversationState.CONSULTA_GENERAL)
        except Exception as exc:  # noqa: BLE001 — universal safety net (CLAUDE.md §2.3):
            # any unexpected failure must end in a human handoff, never a crash.
            log.warning(
                "inbound.decide_failed", conversation_id=str(conversation_id), error=str(exc)
            )
            return _Decision(reply_body=None, derive=True, reason=f"decide failed: {exc}")
