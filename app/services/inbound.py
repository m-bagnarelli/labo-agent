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
extraction pipeline runs (download → bucket → vision, a few seconds) and its
outcome is applied in Tx3 with the same state re-check. The post-extraction
flow is a deterministic chain — the patient never gets the whole interpreted
order recited back; each step asks only what is needed to move forward:

    coverage (or ask) → sede (if undefined) → dni (if the order lacks it,
    validated against LabWin) → closing ("acercate a [sede]").

Known gap, accepted for F2: if the process dies between the ack and Tx3 the
patient got the ack without the outcome — in F3 the pipeline moves behind the
durable outbox.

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
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation
from app.prompts.consulta_general import build_system_prompt
from app.providers.knowledge import CoverageEntry, normalize
from app.providers.labwin import LabWinError, LabWinProvider
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.tenants import TenantRepository
from app.services.coverage import InsurerMatch, match_insurer
from app.services.handoff import derive_to_human, enqueue_reply
from app.services.order_intent import detect_order_intent
from app.services.security import SECURITY_REPLY, detect_injection

log = structlog.get_logger(__name__)

HUMAN_STATES = frozenset(
    {ConversationState.DERIVADO_HUMANO, ConversationState.CONTROLADO_POR_HUMANO}
)
# States where a text message enters the general-query LLM loop.
LLM_STATES = frozenset(
    {ConversationState.INICIO, ConversationState.CONSULTA_GENERAL, ConversationState.CONFIRMADA}
)

# How many unreadable / not-an-order photos, bad DNI answers or ambiguous sede
# answers before handing off to a human.
MAX_ATTEMPTS = 2

# Patient-facing copy is rioplatense Spanish, in the sober tone of an
# Argentine laboratory admin — natural and professional, no emojis.
IMAGE_REPLY = (
    "Gracias por la imagen. No la pude procesar en este momento. "
    "Si tenés una consulta, escribime por acá."
)
UNSUPPORTED_REPLY = (
    "Por ahora solo leo mensajes de texto. Contame por escrito en qué te puedo "
    "ayudar y te respondo enseguida."
)
ORDER_ACK_REPLY = "Dale, recibí la foto. Te estoy revisando la orden, un toque."
ORDER_INVITE_REPLY = (
    "Buen día, sí. Mandame una foto de la orden y te confirmo la cobertura. "
    "Que se vea bien, con la letra clara y sin sombras."
)
ORDER_RESEND_REPLY = (
    "No se leyó bien la orden en la foto. ¿Podés mandarla de nuevo? "
    "De frente y con buena luz."
)
ORDER_UNREADABLE_REPLY = (
    "Sigue sin leerse bien. No pasa nada: te derivo con una persona del laboratorio "
    "para que te ayude con el alta."
)
ORDER_PIPELINE_FAILURE_REPLY = (
    "Se me complicó procesar la foto. Te derivo con una persona del laboratorio para "
    "que te ayude, no te quedás sin respuesta."
)
ORDER_NO_INSURER_ASK = (
    "En la orden no me figura obra social. ¿Tenés obra social o prepaga? "
    "Si sos particular, también lo resolvemos."
)
ORDER_PARTICULAR_REPLY = (
    "Dale. Te va a contactar una persona del laboratorio para pasarte los valores "
    "y coordinar el alta."
)
ORDER_ASK_DNI = "¿Me pasás tu DNI para verificar tus datos?"
ORDER_DNI_INVALID = "No me quedó claro el DNI. ¿Podés escribirlo como número de 7 u 8 dígitos?"
ORDER_DNI_GIVE_UP = (
    "Sigue sin quedarme claro el DNI. Te derivo con una persona del laboratorio "
    "para que te ayude."
)
ORDER_ASK_SEDE = "¿En qué sede te atendés? {sedes}."
ORDER_SEDE_INVALID = "No me quedó claro la sede. {sedes}."
ORDER_SEDE_GIVE_UP = (
    "No me quedó claro en qué sede te atendés. Te derivo con una persona del "
    "laboratorio para que te ayude."
)
CANDIDATE_UNRESOLVED_REPLY = (
    "No me quedó claro cuál es tu cobertura con eso. Se lo paso a una persona "
    "para que lo confirme y te vuelve a contactar."
)


def _coverage_dict(entry: CoverageEntry) -> dict:
    """Coverage fields kept in context to build the closing message."""
    return {
        "name": entry.name,
        "conditions_text": entry.conditions_text,
        "requires_authorization": entry.requires_authorization,
        "order_validity_days": entry.order_validity_days,
    }


def _extract_dni(text: str) -> str | None:
    """A 6–9 digit document number out of free text (Argentine DNI is 7–8)."""
    digits = "".join(c for c in text if c.isdigit())
    if 6 <= len(digits) <= 9:
        return digits
    return None


def _is_particular_reply(text: str) -> bool:
    """The patient answered 'no obra social / soy particular'."""
    q = normalize(text)
    if "particular" in q:
        return True
    if q in ("no", "ninguna", "ninguna obra social", "ninguna prepaga", "sin obra social"):
        return True
    return ("no tengo" in q or "no cuento con" in q) and any(
        word in q for word in ("obra", "social", "prepaga", "cobertura")
    )


_STOP_TOKENS = frozenset(
    {"sede", "de", "datos", "prueba", "la", "el", "en", "me", "atendo",
     "atender", "voy", "a", "sucursal", "por"}
)


def _match_sede(query: str, sedes: list[SedeConfig]) -> SedeConfig | None:
    """Resolve a free-text answer against the tenant's sedes by their
    distinctive name tokens ("la del centro" → Sede Centro). Ambiguous or
    unknown answers return None (the patient is asked again, then handed off)."""
    q = normalize(query)
    hits = []
    for sede in sedes:
        tokens = {
            t for t in normalize(sede.name).replace("(", " ").replace(")", " ").split()
            if t not in _STOP_TOKENS
        }
        if any(token in q for token in tokens):
            hits.append(sede)
    return hits[0] if len(hits) == 1 else None


def _candidate_question(insurer_as_written: str, candidates) -> str:
    lines = [f"No me quedó claro cuál es tu obra social en la orden (dice {insurer_as_written!r}). ¿Cuál es?"]
    lines += [f"• {entry.name}" for entry in candidates]
    lines.append("Respondeme con el nombre tal como figura en tu credencial.")
    return "\n".join(lines)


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


def _merged(context: dict, updates: dict) -> dict:
    merged = dict(context)
    merged.update(updates)
    return merged


class InboundService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        llm=None,
        knowledge=None,
        tenants_by_slug: dict[str, TenantConfig] | None = None,
        history_limit: int = 20,
        extraction=None,
        patient_lookup=None,
    ):
        self._sessionmaker = sessionmaker
        self._llm = llm
        self._knowledge = knowledge
        self._tenants_by_slug = tenants_by_slug or {}
        self._history_limit = history_limit
        self._extraction = extraction
        self._patient_lookup = patient_lookup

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
                    context_updates={"pending_insurer_candidates": [], "pending_question": None},
                )
            # Media pipeline not configured (e.g. local without a bucket).
            return _Decision(reply_body=IMAGE_REPLY)
        if message.type != "text" or not message.text:
            return _Decision(reply_body=UNSUPPORTED_REPLY)
        injected = detect_injection(message.text)
        if injected:
            # Prompt-injection attempt: answer a fixed refusal without ever
            # calling the LLM, and never escalate (ADR 0008).
            log.warning("security.injection_detected", category=injected)
            return _Decision(reply_body=SECURITY_REPLY)
        if state == ConversationState.VERIFICANDO_COBERTURA:
            return await self._decide_verifying_text(message.text, context, tenant_slug)
        if state == ConversationState.PIDIENDO_DATOS:
            return await self._decide_datos_text(message.text, context, tenant_slug)
        if state == ConversationState.CONFIRMACION_PACIENTE:
            return await self._decide_confirmacion_text(message.text, context, tenant_slug)
        if state == ConversationState.ESPERANDO_ORDEN:
            # Waiting for the order photo but got text: never strand the
            # patient — treat it as a normal turn and return to general chat
            # (a new order announcement will re-invite the photo).
            return await self._decide_text(
                message.text, history, tenant_slug, conversation_id
            )
        if state in (ConversationState.INICIO, ConversationState.CONSULTA_GENERAL) and detect_order_intent(
            message.text
        ):
            # The patient announces a medical order: invite the photo and
            # wait for it (deterministic — the LLM never decides transitions).
            return _Decision(
                reply_body=ORDER_INVITE_REPLY,
                target_state=ConversationState.ESPERANDO_ORDEN,
            )
        if state not in LLM_STATES:
            # Later mid-order states arrive in F3; be safe, hand off.
            return _Decision(reply_body=None, derive=True, reason=f"unexpected state {state}")
        return await self._decide_text(message.text, history, tenant_slug, conversation_id)

    # -- post-extraction flow (F2.5) -----------------------------------------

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
        """Second beat of the order-photo flow: run the pipeline, then apply
        the next patient-facing step in Tx3. Never raises — any failure
        derives with a fixed message."""
        try:
            result = await self._extraction.process_image(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                wa_message_id=wa_message_id,
                media_id=media_id,
            )
            match = await self._match_extracted_insurer(result.extraction)
            decision = await self._route_extraction(result.extraction, match, context,
                                                    tenant_slug)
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

    async def _route_extraction(
        self,
        extraction: OrderExtraction,
        match: InsurerMatch | None,
        context: dict,
        tenant_slug: str,
    ) -> _Decision:
        """First step after a successful extraction: retake, insurer ask or the
        flow chain. Pure routing; the patient is never read the order back."""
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
            if attempts < MAX_ATTEMPTS:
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

        dni = _extract_dni(extraction.document_number or "")
        insurer = (extraction.insurer_name or "").strip()
        if not insurer:
            return _Decision(
                reply_body=ORDER_NO_INSURER_ASK,
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={"pending_question": "obra_social",
                                 "order_document_number": dni,
                                 "order_photo_attempts": 0},
            )
        if match is not None and match.entry is not None:
            merged = _merged(
                context,
                {"order_coverage": _coverage_dict(match.entry),
                 "order_document_number": dni, "order_photo_attempts": 0},
            )
            return await self._advance_flow(tenant_slug, merged)
        if match is not None and match.candidates:
            return _Decision(
                reply_body=_candidate_question(insurer, match.candidates),
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    "pending_insurer_candidates": [e.name for e in match.candidates],
                    "order_document_number": dni, "order_photo_attempts": 0,
                },
            )
        return _Decision(
            reply_body=(
                f"La orden menciona {insurer!r}, pero no la tengo registrada entre las "
                f"coberturas con las que trabajamos. Se lo paso a una persona para que "
                f"lo verifique y te contacta."
            ),
            derive=True,
            reason="insurer not found in coverage sheet",
            context_updates={"order_photo_attempts": 0},
        )

    async def _decide_verifying_text(
        self, text: str, context: dict, tenant_slug: str
    ) -> _Decision:
        """Text while the coverage is being settled: the 'do you have an
        insurer?' answer or the candidate pick."""
        candidates = context.get("pending_insurer_candidates") or []
        if candidates:
            try:
                entries = await self._knowledge.list_coverage() if self._knowledge else []
            except Exception as exc:  # noqa: BLE001 — Sheets down with expired cache
                return _Decision(reply_body=None, derive=True,
                                 reason=f"coverage unavailable during disambiguation: {exc}")
            candidate_entries = [e for e in entries if e.name in candidates]
            match = match_insurer(candidate_entries, text)
            if match is not None and match.entry is not None:
                merged = _merged(
                    context,
                    {"order_coverage": _coverage_dict(match.entry),
                     "pending_insurer_candidates": []},
                )
                return await self._advance_flow(tenant_slug, merged)
            return _Decision(
                reply_body=CANDIDATE_UNRESOLVED_REPLY,
                derive=True,
                reason="candidate not resolved by patient reply",
                context_updates={"pending_insurer_candidates": [],
                                 "pending_question": None},
            )

        if _is_particular_reply(text):
            return _Decision(
                reply_body=ORDER_PARTICULAR_REPLY,
                derive=True,
                reason="patient is particular",
                context_updates={"pending_question": None},
            )
        try:
            entries = await self._knowledge.list_coverage() if self._knowledge else []
        except Exception as exc:  # noqa: BLE001 — Sheets down with expired cache
            return _Decision(reply_body=None, derive=True,
                             reason=f"coverage unavailable: {exc}")
        match = match_insurer(entries, text)
        if match is not None and match.entry is not None:
            merged = _merged(
                context,
                {"order_coverage": _coverage_dict(match.entry), "pending_question": None},
            )
            return await self._advance_flow(tenant_slug, merged)
        if match is not None and match.candidates:
            return _Decision(
                reply_body=_candidate_question(text, match.candidates),
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    "pending_insurer_candidates": [e.name for e in match.candidates],
                },
            )
        return _Decision(
            reply_body=(
                f"{text!r} no me figura entre las coberturas con las que trabajamos. "
                f"Se lo paso a una persona para que lo verifique y te contacta."
            ),
            derive=True,
            reason="insurer not found in coverage sheet",
            context_updates={"pending_question": None},
        )

    async def _decide_datos_text(
        self, text: str, context: dict, tenant_slug: str
    ) -> _Decision:
        """Text while PIDIENDO_DATOS: the patient's DNI."""
        sede_id = context.get("order_sede_id")
        dni = _extract_dni(text)
        if dni is None:
            attempts = int(context.get("dni_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS:
                return _Decision(
                    reply_body=ORDER_DNI_INVALID,
                    target_state=ConversationState.PIDIENDO_DATOS,
                    context_updates={"dni_attempts": attempts},
                )
            return _Decision(
                reply_body=ORDER_DNI_GIVE_UP,
                derive=True,
                reason="dni not resolved after 2 attempts",
                context_updates={"dni_attempts": 0, "pending_question": None},
            )
        return await self._after_dni(tenant_slug, context, sede_id, dni)

    async def _decide_confirmacion_text(
        self, text: str, context: dict, tenant_slug: str
    ) -> _Decision:
        """Text while CONFIRMACION_PACIENTE: which sede the patient will attend."""
        sede = _match_sede(text, self._tenant_sedes(tenant_slug))
        if sede is None:
            attempts = int(context.get("sede_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS:
                return _Decision(
                    reply_body=ORDER_SEDE_INVALID.format(sedes=self._sedes_names(tenant_slug)),
                    target_state=ConversationState.CONFIRMACION_PACIENTE,
                    context_updates={"sede_attempts": attempts},
                )
            return _Decision(
                reply_body=ORDER_SEDE_GIVE_UP,
                derive=True,
                reason="sede not resolved after 2 attempts",
                context_updates={"sede_attempts": 0, "pending_question": None},
            )
        merged = _merged(context, {"order_sede_id": sede.id, "sede_attempts": 0})
        return await self._advance_flow(tenant_slug, merged)

    async def _advance_flow(self, tenant_slug: str, context: dict) -> _Decision:
        """Next patient-facing step once the coverage is settled:
        ask sede → ask dni → closing. Deterministic; one step per message."""
        sede_id = context.get("order_sede_id")
        if sede_id is None:
            return _Decision(
                reply_body=ORDER_ASK_SEDE.format(sedes=self._sedes_names(tenant_slug)),
                target_state=ConversationState.CONFIRMACION_PACIENTE,
                context_updates={"pending_question": "sede"},
            )
        dni = context.get("order_document_number")
        if dni is None:
            return _Decision(
                reply_body=ORDER_ASK_DNI,
                target_state=ConversationState.PIDIENDO_DATOS,
                context_updates={"pending_question": "dni", "order_sede_id": sede_id},
            )
        return await self._after_dni(tenant_slug, context, sede_id, dni)

    async def _after_dni(
        self, tenant_slug: str, context: dict, sede_id, dni: str
    ) -> _Decision:
        """Closing once the patient's document is known: validate against
        LabWin (best-effort in F2) and give the 'acercate' message."""
        status = await self._patient_status(tenant_slug, sede_id, dni)
        sede = self._sede(tenant_slug, sede_id)
        return _Decision(
            reply_body=_closing_text(context, sede),
            target_state=ConversationState.CONSULTA_GENERAL,
            context_updates={
                "order_patient_status": status,
                "order_sede_id": sede_id,
                "pending_question": None,
                "pending_insurer_candidates": [],
                "order_photo_attempts": 0,
                "dni_attempts": 0,
            },
        )

    async def _patient_status(self, tenant_slug: str, sede_id, dni: str) -> str:
        """'ok' patient exists in LabWin, 'new' they don't, 'unavailable' the
        lookup couldn't run (F2 reads are best-effort — never block the flow)."""
        if self._patient_lookup is not None:
            return self._patient_lookup(tenant_slug, sede_id, dni)
        sede = self._sede(tenant_slug, sede_id)
        if sede is None or not sede.labwin_base_url:
            return "unavailable"
        provider = LabWinProvider(sede.labwin_base_url, sede.labwin_bearer_token)
        try:
            exists = await provider.find_patient("0", dni)
        except LabWinError as exc:
            log.warning("labwin.lookup_failed", sede=sede.id, error=str(exc))
            return "unavailable"
        return "ok" if exists else "new"

    # -- tenant helpers -------------------------------------------------------

    def _tenant_sedes(self, tenant_slug: str) -> list[SedeConfig]:
        tenant = self._tenants_by_slug.get(tenant_slug)
        return list(tenant.sedes) if tenant else []

    def _sede(self, tenant_slug: str, sede_id) -> SedeConfig | None:
        tenant = self._tenants_by_slug.get(tenant_slug)
        return tenant.get_sede(sede_id) if tenant else None

    def _sedes_names(self, tenant_slug: str) -> str:
        """Comma-separated sede names for a question prompt."""
        return ", ".join(s.name for s in self._tenant_sedes(tenant_slug))

    # -- general chat ---------------------------------------------------------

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


def _closing_text(context: dict, sede: SedeConfig | None) -> str:
    """The final message: no patient data recited back, just what the patient
    needs — sede, coverage conditions verbatim, and how to proceed."""
    coverage = context.get("order_coverage") or {}
    sede_name = sede.name if sede else "(sede pendiente)"
    lines = [f"Listo. Tu orden quedó registrada en **{sede_name}**."]
    if coverage.get("name"):
        lines.append(f"Te confirmo la cobertura: **{coverage['name']}**.")
    body = "\n".join(lines)
    if coverage.get("conditions_text"):
        body += f"\n\n{coverage['conditions_text']}"
    extras = []
    if coverage.get("requires_authorization"):
        extras.append("Requiere autorización previa.")
    if coverage.get("order_validity_days"):
        extras.append(f"Vigencia de la orden: {coverage['order_validity_days']} días.")
    if extras:
        body += "\n\n" + "\n".join(extras)
    if sede and sede.opening_hours:
        body += f"\n\nTe esperamos de {sede.opening_hours}. Acercate cuando puedas para hacerte los estudios."
    else:
        body += "\n\nAcercate cuando puedas para hacerte los estudios."
    return body
