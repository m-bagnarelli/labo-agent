"""Inbound message pipeline: dedupe → decide (FSM + LLM) → reply.

Two transactions per message (ADR 0005):

- Tx1 persists the inbound exactly once (dedupe + advisory lock, unchanged
  from F0) and snapshots the conversation state + recent history. It commits
  before any slow work, so the message survives whatever happens next.
- The decision runs outside any transaction: it may include an LLM call that
  takes seconds, and neither the advisory lock nor a DB connection may be
  held that long.
- Tx2 re-acquires the lock, re-reads the state (an operator may have taken
  control while the model was thinking — in that case the drafted reply is
  discarded and the agent stays silent), then applies the validated state
  transition and enqueues the reply in the same transaction (F0 invariant).

Structural guarantee: every accepted message produces either a reply or a
derivation-with-reply. Any failure while deciding — LLMError,
KnowledgeUnavailable, anything — degrades to DERIVADO_HUMANO with a fixed
message; no input leaves a patient without an answer (F1 exit criterion).

The LLM proposes, this service disposes: intents and insurer mentions coming
back from the model are inputs to deterministic code; coverage conditions are
quoted verbatim from the sheet, appended by code, never rewritten.
"""

import uuid
from dataclasses import dataclass

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.conversation import ConversationState, can_transition
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation
from app.prompts.consulta_general import build_system_prompt
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.tenants import TenantRepository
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

# Patient-facing copy is rioplatense Spanish.
IMAGE_REPLY = (
    "¡Gracias por la imagen! La carga de órdenes médicas por foto está en desarrollo, "
    "así que todavía no puedo procesarla. Si tenés una consulta, escribime por acá."
)
UNSUPPORTED_REPLY = (
    "Por ahora solo puedo leer mensajes de texto. Contame por escrito en qué te puedo "
    "ayudar y te respondo enseguida."
)


@dataclass(frozen=True)
class _Decision:
    """What Tx2 must apply for one inbound message."""

    reply_body: str | None  # None only when derive=True (handoff sends its own copy)
    target_state: ConversationState | None = None  # None = keep current state
    derive: bool = False
    reason: str = ""


class InboundService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        llm=None,
        knowledge=None,
        tenants_by_slug: dict[str, TenantConfig] | None = None,
        history_limit: int = 20,
    ):
        self._sessionmaker = sessionmaker
        self._llm = llm
        self._knowledge = knowledge
        self._tenants_by_slug = tenants_by_slug or {}
        self._history_limit = history_limit

    async def handle(self, message: InboundMessage) -> bool:
        """Process one inbound message. Returns True if it was accepted, False
        if it was a duplicate or could not be attributed to a tenant."""
        logger = log.bind(wa_message_id=message.wa_message_id, wa_phone=message.from_phone)

        # Tx1 — persist exactly once, snapshot state + history.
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
            history = await MessageRepository(session).recent_history(
                conversation_id, limit=self._history_limit, exclude_message_id=inserted
            )

        logger.info("inbound.accepted", type=message.type, state=state.value)

        # A human owns this conversation: persist (done) and stay silent.
        if state in HUMAN_STATES:
            logger.info("inbound.silenced", state=state.value)
            return True

        decision = await self._decide(message, state, history, tenant_slug, conversation_id)

        # Tx2 — re-check state under the lock, transition + enqueue atomically.
        async with self._sessionmaker() as session, session.begin():
            await ConversationRepository(session).acquire_lock(conversation_id)
            conversation = await session.get(Conversation, conversation_id)
            current = ConversationState(conversation.state)
            if current in HUMAN_STATES:
                # An operator intervened while we were deciding.
                logger.info("inbound.reply_discarded", state=current.value)
                return True

            if decision.derive:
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
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> _Decision:
        """Route by message type and state. Never raises: any failure becomes
        a derivation so the patient always gets an answer."""
        if message.type == "image":
            # Order-photo intake is F2; acknowledged with a fixed reply.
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
        if state not in LLM_STATES:
            # Mid-order states (F2/F3) don't exist yet; be safe, hand off.
            return _Decision(reply_body=None, derive=True, reason=f"unexpected state {state}")
        return await self._decide_text(message.text, history, tenant_slug, conversation_id)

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
                    reply_body=None, derive=True,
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
