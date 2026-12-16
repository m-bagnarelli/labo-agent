"""The desk engine: one patient turn, from unhandled messages to one reply (ADR 0061).

`process_turn` is the `conversation_turn` job. It loads the conversation,
its open form and every unhandled inbound message (a burst is one turn),
runs the model with the desk tools for at most `max_steps` steps, and
applies the result in one transaction: form, handled messages, the reply,
the conversation state, any LabWin write to enqueue, and the turn
transcript for the operator. Nothing is applied if the conversation moved
underneath (optimistic `version`): `StaleTurn`, which the worker requeues
at once without counting it as a failed attempt.

What the model never decides: which messages are consumed, the text of
messages with consequences (templates), whether a write happens (the
confirmation guard), and when a person takes over after repeated failures.
A transient model failure raises so the worker retries with backoff; the
last attempt derives. A step cut off by `max_tokens` derives at once (its
text is never sent). The patient is never left without a reply.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.agenda import HomeVisit
from app.domain.conversation import ConversationState, can_transition, state_for_form
from app.domain.form import FactSource, FormStatus, IntakeForm, Practice
from app.domain.order import (
    ORDER_MESSAGE_TYPES,
    ExtractedPractice,
    OrderExtraction,
    OrderStatus,
)
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, LabwinWrite, Message, Order, OutboxItem, Request, Tenant
from app.prompts.desk import build_desk_system, state_block
from app.providers.knowledge import normalize
from app.providers.labwin import LabWinError, LabWinProvider
from app.providers.llm import LLMError
from app.providers.whatsapp import TAP_TYPE
from app.redact import mask_digit_runs
from app.repositories.agendas import AgendaRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import UNDELIVERED_TYPE, MessageRepository
from app.repositories.orders import OrderRepository
from app.repositories.outbox import (
    OUTBOX_TYPE_LABWIN_CREATE,
    OUTBOX_TYPE_ORDER_EXTRACT,
    OUTBOX_TYPE_SEND_TEXT,
    OutboxRepository,
)
from app.repositories.requests import RequestRepository, to_form
from app.repositories.tenants import TenantRepository
from app.repositories.turn_debug import TurnDebugRepository
from app.services import handoff, labwin_export
from app.services.agendas import SlotTaken, book, open_slots
from app.services.alerts import Alerts
from app.services.coverage import InsurerMatch, match_insurer
from app.services.desk import choices as options
from app.services.desk import home_visit as visits
from app.services.desk import templates
from app.services.desk.tools import (
    WEEKDAYS,
    DeskTools,
    DeskTurn,
    KnowledgeSource,
    practice_names,
    practice_visit,
    study_practices,
    tool_definitions,
    tool_result_block,
)
from app.services.extraction import ExtractionError
from app.services.gates import check_practices
from app.services.handoff import WRITING_NOTICE, derive_to_human, enqueue_reply
from app.services.intake import build_pacientes_payload
from app.services.labwin_tables import TablesUnavailable
from app.services.reset import RESET_ACK_EMOJI, reset_conversation
from app.services.study_preparation import Preparation, preparations_for
from app.services.validators import validate_dni

log = structlog.get_logger(__name__)

RESET_COMMAND = "/reset"
# «Estoy registrando la orden» (`WRITING_NOTICE`) goes out only if the alta
# is still running this long after the patient confirmed.
WRITING_NOTICE_DELAY_SECONDS = 8
# What a doctor writes on the coverage line of a private-pay order. «Consumidor
# final» is the tax category, which laboratories treat as particular.
PRIVATE_PAY_ON_ORDER = frozenset({"particular", "consumidor final", "consumidores finales"})
# A tap on an option reads as text (ADR 0078).
TEXT_TYPES = frozenset({"text", TAP_TYPE})
HUMAN_STATES = frozenset(
    {ConversationState.DERIVADO_HUMANO, ConversationState.CONTROLADO_POR_HUMANO}
)
# Tool-call markup the model sometimes writes as text instead of a tool_use
# block. It must never reach a patient.
TOOL_MARKUP = re.compile(r"<\s*/?\s*(?:[a-z_]+:)?(?:invoke|function_calls|parameter)\b", re.I)


def order_dni_note(dni: str | None, *, required: bool) -> str:
    """What the model is told about the DNI once the order is read. A
    laboratory without LabWin's API never asks for it (ADR 0100)."""
    if dni:
        return "El DNI se leyó de la orden."
    if required:
        return "El DNI no se pudo leer de la orden: pedíselo."
    return "El laboratorio no necesita el DNI: no se lo pidas."


class StaleTurn(RuntimeError):
    """The conversation changed while the turn ran. The worker requeues the
    turn without counting an attempt: the next run reads the new state."""


@dataclass
class _Snapshot:
    conversation_id: uuid.UUID
    tenant: TenantConfig
    tenant_row_id: uuid.UUID
    wa_phone: str
    state: ConversationState
    version: int
    form: IntakeForm
    extraction: OrderExtraction | None
    history: list[Message]
    pending: list[Message]
    # The order row of the photo the form is waiting for, once vision wrote
    # it: that row is the "order was read" event (ADR 0061 #7).
    photo_order: Order | None = None
    photo_message_id: uuid.UUID | None = None
    # The last closed request, when none is open: so a question after the
    # closing is answered instead of re-opening the same request.
    previous: dict | None = None
    # A reply is already queued (not sent yet, so not in `history`): this is
    # not the first touch, whatever the history says.
    queued_reply: bool = False
    # The welcome went out at the start of this turn (`_welcome_now`).
    welcomed: bool = False
    # The order's lines as checked on read, kept on the order when the turn
    # goes on: the dossier shows what each line became before the gates run.
    read_check: dict | None = None
    # What the order asks for that the laboratory does not do, in code's
    # words, for a closing or hand-off that ends the read turn (ADR 0103).
    read_not_offered: list[str] = field(default_factory=list)
    # The laboratory's active home-visit agenda and its free slots (ADR 0107).
    home_visit: visits.HomeVisitAgenda | None = None


@dataclass
class _Outcome:
    reply: str | None
    derive: bool = False
    reason: str = ""
    enqueue_write: bool = False
    validated_data: dict | None = None
    summary_sent: bool = False
    # Photo to read: (wa_message_id, media_id).
    extract: tuple[str, str] | None = None
    transcript: list[dict] = field(default_factory=list)
    # First-touch welcome, sent as its own bubble before `reply` (ADR 0072).
    welcome: str | None = None
    # `reply` is a delayed notice the write outcome cancels if it is first.
    notice: str | None = None
    # Options to tap under `reply` (ADR 0078).
    choices: options.Choices | None = None
    # Anthropic refused our account: the error, alerted to the developers.
    model_account: str | None = None
    # A home visit closed without a LabWin write: book its slot (ADR 0107).
    book_home_visit: bool = False


class DeskEngine:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        llm,
        knowledge_for: Callable[[str], KnowledgeSource] | None,
        tables,
        tenants_by_slug: dict[str, TenantConfig],
        whatsapp=None,
        extraction=None,
        reset_command_enabled: bool = False,
        history_limit: int = 60,
        max_steps: int = 4,
        labwin_factory: Callable[[str, str | None], LabWinProvider] = LabWinProvider,
        alerts: Alerts | None = None,
        supersede_window_seconds: float = 0.0,
        georef=None,
    ):
        self._sessionmaker = sessionmaker
        self._llm = llm
        # Tenant slug -> that tenant's coverage and studies (ADR 0067).
        self._knowledge_for = knowledge_for
        self._tables = tables
        self._tenants = tenants_by_slug
        self._whatsapp = whatsapp
        self._extraction = extraction
        self._reset_enabled = reset_command_enabled
        self._history_limit = history_limit
        self._max_steps = max_steps
        self._labwin_factory = labwin_factory
        # Failure alerts for the developers (ADR 0095); off without a channel.
        self._alerts = alerts
        # A message that lands while the turn runs supersedes it (ADR 0099);
        # 0 turns it off.
        self._supersede_window = timedelta(seconds=supersede_window_seconds)
        # Locates home-visit addresses (ADR 0107); None hands those off.
        self._georef = georef

    # -- entry points ------------------------------------------------------------

    async def process_turn(
        self, payload: dict, *, attempts: int = 0, max_attempts: int = 1
    ) -> None:
        conversation_id = uuid.UUID(payload["conversation_id"])
        logger = log.bind(conversation_id=str(conversation_id))
        # Before anything reads the form: `/reset` must work on a thread
        # whose stored state this code cannot read.
        if await self._reset_if_requested(conversation_id):
            logger.info("desk.reset")
            return
        snap = await self._load(conversation_id)
        if snap is None or (
            not snap.pending and snap.photo_order is None and not snap.form.resume_note
        ):
            return
        if snap.state in HUMAN_STATES:
            await self._mark_handled(snap)
            logger.info("desk.silenced", state=snap.state.value)
            return
        images = [m for m in snap.pending if m.type in ORDER_MESSAGE_TYPES and m.media_ref]
        if snap.form.status is FormStatus.WRITING or (
            snap.form.status is FormStatus.EXTRACTING and snap.photo_order is None
        ):
            # In flight (ADR 0047): text waits for the outcome; a second photo
            # is acknowledged and not read.
            if images and snap.form.status is FormStatus.EXTRACTING:
                await self._apply(snap, _Outcome(reply=templates.PHOTO_WHILE_READING))
            else:
                await self._mark_handled(snap)
            logger.info("desk.in_flight_held", status=snap.form.status.value)
            return

        texts = [m for m in snap.pending if m.type in TEXT_TYPES and (m.content or "").strip()]
        events: list[str] = []
        if snap.form.resume_note:
            # The laboratory resolved what the request was handed off for
            # (ADR 0073): told once, on this turn.
            events.append(snap.form.resume_note)
            snap.form.resume_note = None
        if snap.photo_order is not None:
            outcome, read_events = await self._read_order(snap)
            events.extend(read_events)
            if outcome is None:
                outcome = await self._converse(snap, texts, attempts, max_attempts, events)
                if outcome.validated_data is None:
                    outcome.validated_data = snap.read_check
        elif images:
            outcome = self._start_photo(snap, images[-1])
        elif not texts and not events:
            outcome = _Outcome(reply=templates.UNSUPPORTED_MEDIA)
        elif _first_touch(snap) and _only_greets(texts):
            # Nothing for the model to answer: the whole welcome, at once.
            outcome = _Outcome(
                reply=templates.welcome(snap.tenant.name, snap.tenant.assistant_name)
            )
            snap.welcomed = True
        else:
            if _first_touch(snap):
                await self._welcome_now(snap)
            outcome = await self._converse(snap, texts, attempts, max_attempts, events)
        if _first_touch(snap) and not snap.welcomed and not outcome.derive:
            _welcome(snap, outcome)
        await self._apply(snap, outcome)
        logger.info(
            "desk.turn_applied",
            derived=outcome.derive,
            status=snap.form.status.value,
            steps=len(outcome.transcript),
        )

    async def _superseded(self, messages: MessageRepository, snap: _Snapshot) -> bool:
        """A patient message arrived after this turn read its burst (ADR 0099):
        answering now would reply to half of what they said («Sí» and then
        «¿cuánto sale?»). Only while the burst's first message is younger than
        the window, so a patient who keeps typing still gets an answer."""
        if self._supersede_window <= timedelta(0):
            return False
        if snap.pending:
            oldest = min(m.created_at for m in snap.pending)
            if datetime.now(UTC) - oldest > self._supersede_window:
                return False
        seen = {m.id for m in snap.pending}
        return any(m.id not in seen for m in await messages.unhandled_inbound(snap.conversation_id))

    async def _welcome_now(self, snap: _Snapshot) -> None:
        """Queue the welcome before the model runs, so the patient reads
        something in seconds instead of after the whole turn (ADR 0072).
        Its own transaction, without bumping the version: the turn applies
        on the snapshot it read. A retried turn finds the queued reply
        (`queued_reply`) and does not welcome twice."""
        async with self._sessionmaker() as session, session.begin():
            await ConversationRepository(session).acquire_lock(snap.conversation_id)
            conversation = await session.get(Conversation, snap.conversation_id)
            if ConversationState(conversation.state) in HUMAN_STATES:
                return
            await enqueue_reply(
                session,
                conversation,
                templates.welcome_intro(snap.tenant.name, snap.tenant.assistant_name),
            )
        snap.welcomed = True

    def _start_photo(self, snap: _Snapshot, image: Message) -> _Outcome:
        """A photo is not a model turn: read it, and say so."""
        if self._extraction is None:
            return _Outcome(reply=templates.HANDOFF, derive=True, reason="vision not configured")
        snap.form.start_photo(image.wa_message_id)
        return _Outcome(reply=templates.PHOTO_ACK, extract=(image.wa_message_id, image.media_ref))

    async def _read_order(self, snap: _Snapshot) -> tuple[_Outcome | None, list[str]]:
        """Put what vision read on the form. An unreadable photo asks for
        another (code, no model); an order whose study lines were all seen
        but none read hands off at once — another photo does not fix
        handwriting (ADR 0070 amendment); a read order becomes an event line
        for the model, which continues the request from there."""
        form = snap.form
        extraction = OrderExtraction.model_validate(snap.photo_order.extraction or {})
        form.awaiting_photo = None
        form.status = FormStatus.COLLECTING
        practices = [p for p in extraction.practices if (p.name or "").strip()]
        unread = int(extraction.unread_practice_count or 0)
        if extraction.is_medical_order and not practices and unread:
            # The order is on the request, so the dossier shows it and the
            # lines nobody could read.
            form.order_id = snap.photo_order.id
            form.unread_practice_count = unread
            form.record("has_order", True, FactSource.FROM_ORDER)
            return _Outcome(
                reply=templates.HANDOFF_ORDER_UNREAD,
                derive=True,
                reason=f"order studies unreadable ({unread} lines)",
            ), []
        if not extraction.is_medical_order or not practices:
            used = form.note_failure("order_photo")
            if form.budget_spent("order_photo"):
                return _Outcome(
                    reply=templates.HANDOFF,
                    derive=True,
                    reason=f"order photo unreadable after {used} tries",
                ), []
            return _Outcome(reply=templates.PHOTO_RETAKE), []

        form.order_id = snap.photo_order.id
        snap.extraction = extraction
        form.unread_practice_count = unread
        form.record(
            "practices",
            [
                Practice(as_written=p.name.strip(), abbreviation=p.abbreviation).model_dump()
                for p in practices
            ],
            FactSource.FROM_ORDER,
        )
        form.record("has_order", True, FactSource.FROM_ORDER)
        dni = validate_dni(candidate=extraction.document_number or "")
        if dni:
            form.record("dni", dni, FactSource.FROM_ORDER)

        parts = [
            "Se leyó la orden. Estudios: " + ", ".join(p.name.strip() for p in practices) + "."
        ]
        if form.unread_practice_count:
            parts.append(
                f"{form.unread_practice_count} renglón(es) no se pudieron leer: los revisa el "
                "laboratorio. No se lo menciones al paciente."
            )
        parts.append(order_dni_note(dni, required=snap.tenant.has_labwin_api))
        insurer = (extraction.insurer_name or "").strip()
        # A coverage the patient already gave wins over the order (form.record).
        stated = templates.coverage_label(form.value("insurer"), form.is_particular())
        if normalize(insurer) in PRIVATE_PAY_ON_ORDER:
            # The doctor wrote the order as private pay: no sheet lookup.
            form.record("particular", True, FactSource.FROM_ORDER)
            if form.is_particular():
                parts.append(
                    "La orden dice particular: no le preguntes la cobertura. Si el paciente "
                    "dice que se atiende con una obra social o prepaga, anotala."
                )
            else:
                parts.append(
                    f"La orden dice particular, pero el paciente dijo {stated}; queda así."
                )
        elif insurer:
            match = await self._insurer_match(snap.tenant.id, insurer)
            entry = match.entry if match is not None else None
            if entry is not None:
                form.record("insurer", entry.name, FactSource.FROM_ORDER)
                if form.value("insurer") == entry.name:
                    parts.append(f"La orden trae la obra social {entry.name}: no se la pidas.")
                else:
                    parts.append(
                        f"La orden dice {entry.name}, pero el paciente dijo {stated}; queda así."
                    )
            elif stated is None and match is not None and match.candidates:
                # Several rows go by that name (ADR 0105: «UCMQ» is Unidad
                # Coronaria with or without Método): the patient picks.
                parts.append(
                    f"La orden dice «{insurer}», que en la planilla puede ser: "
                    f"{', '.join(e.name for e in match.candidates)}. En este turno llamá "
                    f"record_field con field insurer y value «{insurer}»: el sistema le ofrece "
                    "la lista para que elija la suya."
                )
            elif stated is None:
                # It was read; say so, or the model tells the patient it could not be.
                parts.append(
                    f"La orden dice «{insurer}», que no figura entre las coberturas de la "
                    "planilla: preguntale con qué cobertura se atiende, sin decirle que no se "
                    "pudo leer."
                )
        handoff, snap.read_check = await self._unknown_practices(snap.tenant.id, practices)
        if handoff is not None:
            return handoff, []
        kinds = _not_offered_kinds(snap.read_check)
        if kinds:
            parts.append(
                f"La orden también pide {', '.join(kinds)}, que el laboratorio no hace: "
                "decí solo «No hacemos …», nombrándolo, sin explicar qué pasa con ese estudio, y "
                "en el mismo mensaje escribí la pregunta del dato que falta. Si la pregunta habla "
                "de los estudios, nombrá los que sí hacemos o decí «los estudios», nunca un «la» o "
                "un «lo» solo."
            )
            snap.read_not_offered = [templates.not_offered(kinds)]
        return None, [" ".join(parts)]

    async def _unknown_practices(
        self, tenant_slug: str, practices: list[ExtractedPractice]
    ) -> tuple[_Outcome | None, dict | None]:
        """The practice gates, run as soon as the order is read: a study LabWin
        does not know hands off now, naming it, instead of after the patient
        answered for sede and DNI. Report-only (production) logs and goes on;
        unreadable tables leave the decision to `complete_request`.

        Also returns the check (`validated_data` shape), kept on the order when
        the turn goes on; `complete_request` replaces it with the full gates."""
        if self._tables is None:
            return None, None
        try:
            tables = await self._tables.get(tenant_slug)
        except TablesUnavailable as exc:
            log.warning("desk.order_practices_unchecked", error=str(exc))
            return None, None
        checked = check_practices(
            practices, tables.nomen, tables.aliases, tables.context_aliases, tables.not_done
        )
        validated = {"practices": checked.practices, "report": checked.findings}
        if not checked.critical:
            return None, validated
        unknown = checked.unknown()
        if not unknown:
            # Only administrative lines, or studies the laboratory does not
            # do: nothing to name, the generic notice.
            said = templates.not_offered(checked.not_offered())
            return _Outcome(
                reply=f"{said}\n\n{templates.HANDOFF}" if said else templates.HANDOFF,
                derive=True,
                reason="order has no LabWin studies",
                validated_data=validated,
            ), validated
        said = templates.not_offered(checked.not_offered())
        to_review = templates.handoff_practices_to_review(unknown, from_order=True)
        return _Outcome(
            reply=f"{said}\n\n{to_review}" if said else to_review,
            derive=True,
            reason="order practices not in Nomen",
            validated_data=validated,
        ), validated

    async def _close_audit(
        self, audit_id, status: str, response: dict | None, status_code: int | None
    ) -> None:
        async with self._sessionmaker() as session, session.begin():
            row = await session.get(LabwinWrite, audit_id)
            if row is not None:
                row.status, row.response, row.status_code = status, response, status_code

    def _knowledge(self, tenant_slug: str) -> KnowledgeSource | None:
        return self._knowledge_for(tenant_slug) if self._knowledge_for else None

    async def _timing(self, tenant_slug: str) -> dict[str, tuple[tuple[int, ...], int]]:
        """The catalog's days and turnaround (ADR 0074); empty if unreadable —
        the closing then keeps the sede's hours and says nothing more."""
        if self._tables is None:
            return {}
        try:
            return (await self._tables.get(tenant_slug)).timing
        except TablesUnavailable:
            return {}

    async def _preparations(self, tenant_slug: str) -> dict[str, Preparation]:
        """The laboratory's preparation texts (ADR 0108); empty if unreadable —
        the closing then says nothing about preparation, as before."""
        if self._tables is None:
            return {}
        try:
            return (await self._tables.get(tenant_slug)).preparations
        except TablesUnavailable:
            return {}

    async def _insurer_entry(self, tenant_slug: str, mention: str):
        match = await self._insurer_match(tenant_slug, mention)
        return match.entry if match is not None else None

    async def _insurer_match(self, tenant_slug: str, mention: str) -> InsurerMatch | None:
        knowledge = self._knowledge(tenant_slug)
        if knowledge is None:
            return None
        try:
            entries = await knowledge.list_coverage()
        except Exception as exc:  # noqa: BLE001 — the model asks instead
            log.warning("desk.coverage_unavailable", error=str(exc))
            return None
        return match_insurer(entries, mention)

    async def give_up(self, conversation_id: uuid.UUID, *, reason: str) -> None:
        """A conversation effect failed for good: tell the patient a person
        takes over, derive, close the form and consume what they wrote."""
        async with self._sessionmaker() as session, session.begin():
            await handoff.give_up(session, conversation_id, reason=reason)

    async def process_extraction(self, payload: dict, *, outbox_item_id: int) -> None:
        """Read one order photo, store the `orders` row, and ask for a turn.

        The form is not touched here: the turn reads the row under
        per-conversation serialization, so a running turn cannot overwrite
        what vision found. Transient failures raise (the worker retries,
        then `give_up`); a photo that cannot succeed on a retry — vision
        rejects it, Meta no longer has it or it is too large — is stored as
        unreadable so the patient is asked for another. Anthropic refusing
        our account is no photo's fault: hand off at once and alert.
        """
        conversation_id = uuid.UUID(payload["conversation_id"])
        if self._extraction is None:
            await self.give_up(conversation_id, reason="vision not configured")
            return
        try:
            extraction = await self._extraction.extract_photo(
                tenant_slug=payload["tenant_slug"],
                conversation_id=conversation_id,
                wa_message_id=payload["wa_message_id"],
                media_id=payload["media_id"],
            )
        except ExtractionError as exc:
            if exc.account:
                # Ours, not the photo's: no retry and no other photo can help.
                log.error("desk.model_account_refused", error=str(exc))
                async with self._sessionmaker() as session, session.begin():
                    await handoff.give_up(
                        session, conversation_id, reason=f"vision account refused: {exc}"
                    )
                    if self._alerts is not None:
                        await self._alerts.model_account(session, str(exc), conversation_id)
                return
            if not exc.rejected:
                raise
            log.warning("desk.photo_rejected", error=str(exc))
            extraction = OrderExtraction(is_medical_order=False, illegible_fields=["image"])
        async with self._sessionmaker() as session, session.begin():
            await OrderRepository(session).create_or_reuse(
                conversation_id, payload["wa_message_id"], extraction.model_dump()
            )
            await OutboxRepository(session).schedule_turn(
                conversation_id,
                payload["tenant_slug"],
                debounce_seconds=0,
                max_wait_seconds=0,
            )

    async def process_write(
        self,
        payload: dict,
        *,
        outbox_item_id: int,
        writes_paused: bool = False,
        attempts: int = 0,
        max_attempts: int = 1,
    ) -> None:
        """`POST /Pacientes` for a confirmed request, then close or hand off.

        The payload is built from the stored order and the form (the DNI the
        patient confirmed). A retryable LabWin error re-raises while attempts
        remain; the retry verifies before creating (ADR 0018). Every attempt
        that reaches a decision is audited in `labwin_writes`, even when an
        operator took the thread meanwhile.

        `writes_paused` is the operator's brake (ADR 0101): the order is prepared
        but nothing goes out and the case goes to a person. It never means a
        failure, and the patient is never told the order was registered.
        """
        conversation_id = uuid.UUID(payload["conversation_id"])
        tenant = self._tenants.get(payload["tenant_slug"])
        sede_id = payload.get("sede_id")
        async with self._sessionmaker() as session:
            request_row = (
                await session.get(Request, uuid.UUID(payload["request_id"]))
                if payload.get("request_id")
                else None
            )
            order = (
                await session.get(Order, uuid.UUID(payload["order_id"]))
                if payload.get("order_id")
                else None
            )
            conversation = await session.get(Conversation, conversation_id)
            sede_row = await TenantRepository(session).get_sede(payload["tenant_slug"], sede_id)
            agenda = (
                await AgendaRepository(session).active_home_visit(conversation.tenant_id)
                if conversation is not None
                else None
            )
        sede = tenant.get_sede(sede_id) if tenant else None
        if None in (request_row, order, conversation, sede_row, sede) or not order.extraction:
            await self.give_up(conversation_id, reason="write references missing")
            return
        form = to_form(request_row)
        if form.status is not FormStatus.WRITING:
            # Already applied by an earlier run of this item (at-least-once).
            log.info("desk.write_already_applied", status=form.status.value)
            return
        extraction = OrderExtraction.model_validate(order.extraction)
        dni = form.value("dni")
        # One rule, named once (ADR 0100/0101): `blocked` is why no write goes out,
        # or None when one does. The audit status, the closing and the transition
        # all read it, so they cannot drift apart.
        will_write = tenant.will_write(writes_paused)
        blocked = None if will_write else tenant.writes_blocked_reason(writes_paused)
        body = build_pacientes_payload(
            extraction=extraction,
            validated_data=order.validated_data or {},
            dni=dni,
            wa_phone=conversation.wa_phone,
        )
        audit = {
            "order_id": order.id,
            "sede_id": sede_row.id,
            "endpoint": "/Pacientes",
            "payload": body,
            "response": None,
            "status_code": None,
            # Why nothing was written (`preingreso`, ADR 0100; `paused`, ADR 0101);
            # `started` is the write path's placeholder, overwritten right below.
            "status": blocked or "started",
        }
        protocol = None
        ok = True
        audit_id = None
        if will_write:
            # Commit "started" before the POST: a run that dies after LabWin
            # answered leaves this row, and the next run verifies before
            # creating instead of writing a second protocol (ADR 0018).
            async with self._sessionmaker() as session, session.begin():
                earlier = (
                    await session.execute(
                        select(func.count())
                        .select_from(LabwinWrite)
                        .where(
                            LabwinWrite.order_id == order.id,
                            LabwinWrite.status.in_(("started", "failed")),
                        )
                    )
                ).scalar_one()
                started = LabwinWrite(**{**audit, "status": "started"})
                session.add(started)
                await session.flush()
                audit_id = started.id
            try:
                provider = self._labwin_factory(sede.labwin_base_url, sede.labwin_token())
                response = await provider.create_order_if_missing(
                    body,
                    "0",
                    dni or extraction.document_number or "",
                    verify_first=attempts > 0 or earlier > 0,
                )
                protocol = response.get("Numero")
                audit.update(response=response, status_code=200, status="success")
            except LabWinError as exc:
                if exc.retryable and attempts + 1 < max_attempts:
                    await self._close_audit(audit_id, "failed", {"error": str(exc)}, None)
                    raise
                log.warning("desk.write_failed", error=str(exc), retryable=exc.retryable)
                audit.update(status="failed", response={"error": str(exc)})
                ok = False

        if ok:
            entry = (
                await self._insurer_entry(payload["tenant_slug"], form.value("insurer"))
                if form.value("insurer")
                else None
            )
            studies = study_practices(order.validated_data, form)
            visit = practice_visit(sede, studies, await self._timing(payload["tenant_slug"]))
            preparations = preparations_for(
                (abbreviation for _, abbreviation in studies),
                await self._preparations(payload["tenant_slug"]),
            )
            notes = [] if form.is_particular() else templates.insurer_notes(entry)
            home = (
                visits.lines_for(form, HomeVisit.model_validate(agenda.home_visit or {}))
                if agenda is not None
                else None
            )
            if will_write:
                reply = templates.closing_registered(
                    sede=sede,
                    protocol_number=protocol,
                    practices=practice_names(order.validated_data, form),
                    coverage=templates.coverage_label(form.value("insurer"), form.is_particular()),
                    requires_authorization=bool(entry and entry.requires_authorization),
                    visit=visit,
                    insurer_notes=notes,
                    home_visit=home,
                    preparations=preparations,
                )
            elif blocked == "paused":
                # The brake (ADR 0101): the order is prepared, nothing goes out,
                # and a person takes over. No closing at all — the derivation
                # notice is what the patient reads, so the agent never claims an
                # outcome it did not produce, and never sends the preingreso copy
                # to a laboratory whose reception expects no manual load.
                reply = None
            else:
                # Preingreso: nothing was written, so no "quedó registrada" and no
                # protocol — reception loads it by hand (ADR 0100).
                reply = templates.closing_preingreso(
                    sede=sede,
                    practices=practice_names(order.validated_data, form),
                    coverage=templates.coverage_label(form.value("insurer"), form.is_particular()),
                    requires_authorization=bool(entry and entry.requires_authorization),
                    visit=visit,
                    insurer_notes=notes,
                    home_visit=home,
                    preparations=preparations,
                    only_sede=tenant.sole_sede is not None,
                )
        else:
            reply = templates.HANDOFF

        async with self._sessionmaker() as session, session.begin():
            await ConversationRepository(session).acquire_lock(conversation_id)
            conversation = await session.get(Conversation, conversation_id)
            if audit_id is None:
                session.add(LabwinWrite(**audit))
            else:
                row = await session.get(LabwinWrite, audit_id)
                row.status = audit["status"]
                row.response = audit["response"]
                row.status_code = audit["status_code"]
            stored = await session.get(Order, order.id)
            if ok:
                stored.status = (
                    OrderStatus.LOADED.value if protocol else OrderStatus.CONFIRMED.value
                )
                stored.labwin_numero = protocol
                stored.labwin_sucursal = (audit["response"] or {}).get("Sucursal")
            else:
                stored.status = OrderStatus.FAILED.value
            if ok and blocked == "preingreso":
                # The order waits for the sede's next LabWin TXT (ADR 0109).
                await labwin_export.queue_order(
                    session,
                    tenant_id=conversation.tenant_id,
                    sede_id=sede_row.id,
                    order_id=order.id,
                    request_id=request_row.id,
                )
            form.status = FormStatus.DONE if (ok and will_write) else FormStatus.HUMAN
            # A home visit books its slot with the closing (ADR 0107); one that
            # filled meanwhile goes to a person, the order stays as it is.
            visit_unbooked = (
                ok
                and form.is_home_visit
                and not form.home_visit_by_insurer
                and not await self._book_home_visit(
                    session, form, conversation_id, conversation.tenant_id
                )
            )
            if visit_unbooked:
                form.status = FormStatus.HUMAN
                reply = templates.HANDOFF
            await RequestRepository(session).save_form(form)
            conversation.version += 1
            # The outcome is here: a notice still waiting would only delay it.
            await OutboxRepository(session).cancel_pending_notice(conversation_id, WRITING_NOTICE)
            if not ok and self._alerts is not None:
                await self._alerts.labwin_write_failed(
                    session, str((audit["response"] or {}).get("error") or ""), conversation_id
                )
            current = ConversationState(conversation.state)
            if current in HUMAN_STATES:
                log.info("desk.write_outcome_to_operator", conversation_id=str(conversation_id))
                return
            if reply is not None:
                await enqueue_reply(session, conversation, reply)
            if visit_unbooked:
                await derive_to_human(
                    session, conversation, reason="home visit slot no longer free", notify=False
                )
            elif ok and will_write:
                await ConversationRepository(session).set_state(
                    conversation, ConversationState.DONE.value
                )
            elif ok and blocked == "paused":
                # The brake (ADR 0101): a person takes over and says so; the
                # patient is not left waiting for a load nobody scheduled.
                log.warning("desk.writes_paused", conversation_id=str(conversation_id))
                await derive_to_human(session, conversation, reason="writes paused", notify=True)
            elif ok:
                # Preingreso: nothing was written, so the case waits for reception
                # in its own queue (ADR 0100); «Finalizar → cargada a mano +
                # protocolo» closes it (ADR 0065). No notice to the patient: the
                # closing is already on its way.
                log.info("desk.preingreso_ready", conversation_id=str(conversation_id))
                await ConversationRepository(session).set_state(
                    conversation, ConversationState.PREINGRESO.value
                )
            else:
                await derive_to_human(
                    session, conversation, reason="labwin write failed", notify=False
                )

    # -- load --------------------------------------------------------------------

    async def _load(self, conversation_id: uuid.UUID) -> _Snapshot | None:
        async with self._sessionmaker() as session:
            conversation = await session.get(Conversation, conversation_id)
            if conversation is None:
                return None
            tenant_row = await session.get(Tenant, conversation.tenant_id)
            tenant = self._tenants.get(tenant_row.slug) if tenant_row else None
            if tenant is None:
                log.warning("desk.unknown_tenant", conversation_id=str(conversation_id))
                return None
            messages = MessageRepository(session)
            pending = await messages.unhandled_inbound(conversation_id)
            # Only the current case (ADR 0090): a patient back after a day starts
            # fresh — welcomed again, with no old order or question in the way.
            history = await self._history(session, conversation_id, conversation.case_started_at)
            requests = RequestRepository(session)
            form = await requests.load_open_form(conversation_id, conversation.tenant_id)
            form.assume_sole_sede(tenant.sole_sede.id if tenant.sole_sede else None)
            form.require_dni(tenant.has_labwin_api)
            previous = None
            if form.id is None:
                latest = await requests.latest_for_conversation(conversation_id)
                if latest is not None and latest.created_at >= conversation.case_started_at:
                    try:
                        previous = to_form(latest).state_for_model()
                    except Exception as exc:  # noqa: BLE001 — context only, never a crash
                        log.warning("desk.previous_unreadable", error=repr(exc))
            queued_reply = (
                await session.execute(
                    select(OutboxItem.id)
                    .where(
                        OutboxItem.conversation_id == conversation_id,
                        OutboxItem.type == OUTBOX_TYPE_SEND_TEXT,
                        # Only this case's: a reply sent in an earlier one must
                        # not stop the new case's welcome (ADR 0090).
                        OutboxItem.created_at >= conversation.case_started_at,
                    )
                    .limit(1)
                )
            ).first() is not None
            photo_order = None
            photo_message_id = None
            if form.status is FormStatus.EXTRACTING and form.awaiting_photo:
                photo_order = (
                    await session.execute(
                        select(Order).where(Order.wa_message_id == form.awaiting_photo)
                    )
                ).scalar_one_or_none()
                photo_message_id = (
                    await session.execute(
                        select(Message.id).where(Message.wa_message_id == form.awaiting_photo)
                    )
                ).scalar_one_or_none()
            extraction = None
            if form.order_id is not None:
                order = await session.get(Order, form.order_id)
                if order is not None and order.extraction:
                    extraction = OrderExtraction.model_validate(order.extraction)
            home_visit = await self._home_visit(session, conversation.tenant_id)
            return _Snapshot(
                conversation_id=conversation_id,
                tenant=tenant,
                tenant_row_id=conversation.tenant_id,
                wa_phone=conversation.wa_phone,
                state=ConversationState(conversation.state),
                version=conversation.version,
                form=form,
                extraction=extraction,
                history=history,
                pending=pending,
                previous=previous,
                photo_order=photo_order,
                photo_message_id=photo_message_id,
                queued_reply=queued_reply,
                home_visit=home_visit,
            )

    @staticmethod
    async def _home_visit(
        session: AsyncSession, tenant_id: uuid.UUID
    ) -> visits.HomeVisitAgenda | None:
        agenda = await AgendaRepository(session).active_home_visit(tenant_id)
        if agenda is None:
            return None
        settings = HomeVisit.model_validate(agenda.home_visit or {})
        return visits.HomeVisitAgenda(
            agenda_id=agenda.id,
            sede_id=settings.sede_id or None,
            patient_text=agenda.patient_text,
            settings=settings,
            slots=await open_slots(session, agenda, datetime.now(UTC)),
        )

    @staticmethod
    async def _book_home_visit(
        session: AsyncSession, form: IntakeForm, conversation_id: uuid.UUID, tenant_id: uuid.UUID
    ) -> bool:
        """Book a home visit's slot inside the closing's transaction (ADR
        0107). False when it cannot be booked any more: the slot filled, or
        the agenda went inactive — a person takes it, never an overbooking."""
        agenda = await AgendaRepository(session).active_home_visit(tenant_id)
        slot = form.value("slot") or {}
        if agenda is None or not slot.get("starts_at") or form.id is None:
            return False
        settings = HomeVisit.model_validate(agenda.home_visit or {})
        try:
            await book(
                session,
                agenda,
                request_id=form.id,
                conversation_id=conversation_id,
                starts_at=datetime.fromisoformat(slot["starts_at"]),
                details=visits.booking_details(form, settings),
                now=datetime.now(UTC),
            )
        except SlotTaken:
            return False
        return True

    async def _history(
        self, session: AsyncSession, conversation_id: uuid.UUID, since: datetime
    ) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.created_at >= since)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(self._history_limit)
        )
        rows = list((await session.execute(stmt)).scalars())
        rows.reverse()
        return rows

    # -- the model -----------------------------------------------------------------

    async def _converse(
        self,
        snap: _Snapshot,
        texts: list[Message],
        attempts: int,
        max_attempts: int,
        events: list[str] | None = None,
    ) -> _Outcome:
        if self._llm is None:
            return _Outcome(reply=templates.HANDOFF, derive=True, reason="model not configured")
        turn = DeskTurn(
            tenant=snap.tenant,
            form=snap.form,
            knowledge=self._knowledge(snap.tenant.id),
            tables=self._tables,
            extraction=snap.extraction,
            patient_text="\n".join(m.content or "" for m in texts),
            tapped=frozenset(
                normalize(m.content or "") for m in snap.pending if m.type == TAP_TYPE
            ),
            confirm_taps=_taps_on(snap.pending, options.CONFIRM),
            change_taps=_taps_on(snap.pending, options.CHANGE),
            summary_wa_id=_last_summary_wa_id(snap.history),
            now=datetime.now(UTC),
            last_inbound_at=max((m.created_at for m in snap.pending), default=None),
            ready_at_start=snap.form.status is FormStatus.READY,
            home_visit=snap.home_visit,
            georef=self._georef,
        )
        for text in snap.read_not_offered:
            turn.say_not_offered(text)
        tools = DeskTools(turn)
        messages = self._messages(snap, events or [], now=turn.now)
        system = build_desk_system(snap.tenant, home_visits=snap.home_visit is not None)
        transcript: list[dict] = []
        # Text the model writes next to its tool calls is part of the reply:
        # all steps are joined into one message (never several bubbles).
        said: list[str] = []
        finished = False

        for step in range(1, self._max_steps + 1):
            try:
                response = await self._llm.desk_turn(
                    system=system,
                    messages=messages,
                    tools=tool_definitions(home_visits=snap.home_visit is not None),
                    conversation_id=str(snap.conversation_id),
                    tenant_id=snap.tenant.id,
                    step=step,
                )
            except LLMError as exc:
                if exc.retryable and attempts + 1 < max_attempts:
                    raise
                if exc.account:
                    log.error("desk.model_account_refused", error=str(exc))
                return _Outcome(
                    reply=templates.HANDOFF,
                    derive=True,
                    reason=f"model failed: {exc}",
                    transcript=transcript,
                    model_account=str(exc) if exc.account else None,
                )
            if response.stop_reason == "refusal":
                return _Outcome(
                    reply=templates.HANDOFF,
                    derive=True,
                    reason="model refusal",
                    transcript=transcript,
                )
            text_out = "".join(b.text for b in response.content if b.type == "text").strip()
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            entry: dict = {
                "step": step,
                "stop": response.stop_reason,
                "text": text_out,
                "tools": [],
            }
            transcript.append(entry)
            if response.stop_reason == "max_tokens":
                # Cut off mid-sentence or mid tool call: neither this step's
                # text nor its tools are used.
                entry["dropped"] = "max_tokens"
                log.warning("desk.max_tokens", conversation_id=str(snap.conversation_id))
                return _Outcome(
                    reply=templates.HANDOFF,
                    derive=True,
                    reason="model output hit max_tokens",
                    transcript=transcript,
                )
            if TOOL_MARKUP.search(text_out):
                # Never sent. Without a real tool call, ask for the step
                # again; running out of steps derives below.
                entry["dropped"] = "tool markup in text"
                log.warning("desk.tool_markup_dropped", conversation_id=str(snap.conversation_id))
                if not tool_uses:
                    continue
            elif text_out:
                said.append(text_out)
            if response.stop_reason != "tool_use" or not tool_uses:
                finished = True
                break
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in tool_uses:
                result, is_error = await tools.run(block.name, dict(block.input))
                entry["tools"].append(
                    {"name": block.name, "input": block.input, "result": result, "error": is_error}
                )
                results.append(tool_result_block(block.id, result, is_error))
            messages.append({"role": "user", "content": results})
            if turn.terminal is not None:
                finished = True
                break
            if turn.asked is not None:
                # If another call in the step failed, the question may be the
                # wrong one: drop the buttons and let the model see why. Once
                # the question is written, `ask` ends the turn; before that,
                # the next step writes it and the buttons go under it.
                if any(t["error"] for t in entry["tools"]):
                    turn.asked = None
                elif said:
                    finished = True
                    break

        outcome = _Outcome(
            reply=None,
            enqueue_write=turn.enqueue_write,
            validated_data=turn.validated_data,
            transcript=transcript,
            book_home_visit=turn.book_home_visit,
        )
        if turn.terminal is not None:
            outcome.reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
            outcome.derive = turn.terminal.kind == "handoff"
            outcome.summary_sent = turn.terminal.kind == "summary"
            if outcome.summary_sent:
                outcome.choices = options.confirmation()
            if turn.terminal.kind == "writing":
                outcome.notice = WRITING_NOTICE
            outcome.reason = turn.terminal.reason
            return outcome
        reply = "\n\n".join(said)
        if not finished or not reply:
            outcome.reply = templates.HANDOFF
            outcome.derive = True
            outcome.reason = "no reply after tool loop" if not finished else "empty reply"
            return outcome
        if _writes_money(reply, snap.history, turn.citations):
            # Only the model's own text: what the system cites (a price) is
            # code's. Never sent; a person answers (2026-10-28).
            log.warning("desk.model_money_dropped", conversation_id=str(snap.conversation_id))
            outcome.reply = templates.HANDOFF
            outcome.derive = True
            outcome.reason = "model wrote an amount or a discount"
            return outcome
        outcome.reply = _with_citations(reply, turn.citations)
        outcome.choices = _choices(turn, outcome.reply)
        return outcome

    def _messages(self, snap: _Snapshot, events: list[str], *, now: datetime) -> list[dict]:
        """The conversation as API messages, append-only so the prefix caches.

        The unhandled burst is the last user message, with the state block
        (which carries today's date in Argentina)."""
        pending_ids = {m.id for m in snap.pending}
        items: list[dict] = []
        for message in snap.history:
            if message.id in pending_ids:
                continue
            role = "user" if message.direction == "in" else "assistant"
            text = _render(message)
            if not text:
                continue
            if items and items[-1]["role"] == role:
                items[-1]["content"] += "\n" + text
            else:
                items.append({"role": role, "content": text})
        while items and items[0]["role"] == "assistant":
            items.pop(0)
        first_touch = _first_touch(snap)
        burst = "\n".join(t for t in (_render(m) for m in snap.pending) if t)
        if not burst and events:
            burst = (
                "[Sistema] Terminé de leer la orden que mandó el paciente."
                if snap.photo_order is not None
                else "[Sistema] El laboratorio resolvió lo que había quedado pendiente."
            )
        items.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": burst or "[Sistema] (mensaje vacío)"},
                    {
                        "type": "text",
                        "text": state_block(
                            snap.form.state_for_model(),
                            first_touch=first_touch,
                            previous=snap.previous,
                            events=events,
                            today=_today(now),
                        ),
                    },
                ],
            }
        )
        return items

    # -- apply -------------------------------------------------------------------

    async def _apply(self, snap: _Snapshot, outcome: _Outcome) -> None:
        form = snap.form
        if outcome.derive and form.status not in (FormStatus.NONE, FormStatus.HUMAN):
            form.status = FormStatus.HUMAN
        async with self._sessionmaker() as session, session.begin():
            conversations = ConversationRepository(session)
            await conversations.acquire_lock(snap.conversation_id)
            conversation = await session.get(Conversation, snap.conversation_id)
            if conversation.version != snap.version:
                raise StaleTurn(f"version {conversation.version} != {snap.version}")
            messages = MessageRepository(session)
            if await self._superseded(messages, snap):
                # Nothing is sent or saved: the newer turn answers the whole burst.
                raise StaleTurn("a newer message arrived while the turn ran")
            current = ConversationState(conversation.state)
            await messages.mark_handled([m.id for m in snap.pending])
            await self._record_transcript(session, snap, outcome)
            conversation.version += 1
            if current in HUMAN_STATES:
                # An operator took the thread while the model ran: their call.
                log.info("desk.reply_discarded", conversation_id=str(snap.conversation_id))
                return

            if outcome.summary_sent:
                # The guard counts answers from the moment the summary exists,
                # on the database clock — the one `messages.created_at` uses.
                form.summary_sent_at = (await session.execute(select(func.now()))).scalar_one()
            await RequestRepository(session).save_form(form)
            await self._mirror_sede(session, conversation, snap.tenant.id, form)
            if (
                outcome.book_home_visit
                and not outcome.derive
                and not await self._book_home_visit(
                    session, form, snap.conversation_id, snap.tenant_row_id
                )
            ):
                outcome.reply = templates.HANDOFF
                outcome.choices = None
                outcome.derive = True
                outcome.reason = "home visit slot no longer free"
                form.status = FormStatus.HUMAN
                await RequestRepository(session).save_form(form)
            if outcome.validated_data is not None and form.order_id is not None:
                order = await session.get(Order, form.order_id)
                if order is not None:
                    order.validated_data = outcome.validated_data
            if outcome.welcome:
                await enqueue_reply(session, conversation, outcome.welcome)
            if outcome.reply:
                await enqueue_reply(
                    session,
                    conversation,
                    outcome.reply,
                    notice=outcome.notice,
                    delay_seconds=WRITING_NOTICE_DELAY_SECONDS if outcome.notice else 0,
                    choices=outcome.choices.to_payload() if outcome.choices else None,
                )
            if outcome.derive:
                await derive_to_human(session, conversation, reason=outcome.reason, notify=False)
                if outcome.model_account and self._alerts is not None:
                    await self._alerts.model_account(
                        session, outcome.model_account, conversation.id
                    )
                return

            target = state_for_form(form, current)
            if target != current:
                if not can_transition(current, target):
                    await derive_to_human(
                        session, conversation, reason=f"invalid transition {current} -> {target}"
                    )
                    return
                await conversations.set_state(conversation, target.value)
            if outcome.extract is not None:
                wa_message_id, media_id = outcome.extract
                await OutboxRepository(session).enqueue(
                    OUTBOX_TYPE_ORDER_EXTRACT,
                    {
                        "conversation_id": str(snap.conversation_id),
                        "tenant_slug": snap.tenant.id,
                        "wa_message_id": wa_message_id,
                        "media_id": media_id,
                    },
                )
            if outcome.enqueue_write:
                await OutboxRepository(session).enqueue(
                    OUTBOX_TYPE_LABWIN_CREATE,
                    {
                        "conversation_id": str(snap.conversation_id),
                        "tenant_slug": snap.tenant.id,
                        "order_id": str(form.order_id) if form.order_id else None,
                        "request_id": str(form.id) if form.id else None,
                        "sede_id": form.value("sede_id"),
                    },
                )

    @staticmethod
    async def _mirror_sede(session, conversation, tenant_slug: str, form: IntakeForm) -> None:
        """Keep `conversations.sede_id` on the form's sede: the operator queue
        shows and filters by it."""
        slug = form.value("sede_id")
        if not slug:
            return
        sede = await TenantRepository(session).get_sede(tenant_slug, slug)
        if sede is not None and conversation.sede_id != sede.id:
            conversation.sede_id = sede.id

    async def _record_transcript(
        self, session: AsyncSession, snap: _Snapshot, outcome: _Outcome
    ) -> None:
        """One dossier row per turn, on the last message of the burst. Digits masked."""
        anchor = snap.pending[-1].id if snap.pending else snap.photo_message_id
        if anchor is None:
            return
        await TurnDebugRepository(session).record_turn(
            conversation_id=snap.conversation_id,
            inbound_message_id=anchor,
            patient_text=mask_digit_runs("\n".join(_render(m) for m in snap.pending)),
            payload=mask_digit_runs(
                {
                    "engine": "desk",
                    "status": "derived" if outcome.derive else "ok",
                    "reason": outcome.reason,
                    "reply": outcome.reply,
                    "transcript": outcome.transcript,
                }
            ),
        )

    async def _mark_handled(self, snap: _Snapshot) -> None:
        async with self._sessionmaker() as session, session.begin():
            await MessageRepository(session).mark_handled([m.id for m in snap.pending])

    # -- /reset (non-production, ADR 0016/0046) ----------------------------------

    async def _reset_if_requested(self, conversation_id: uuid.UUID) -> bool:
        """Wipe first, then 👍 on the command: testers read it as "ready".
        Reads only messages, never the form, so it rescues any thread."""
        if not self._reset_enabled:
            return False
        async with self._sessionmaker() as session:
            pending = await MessageRepository(session).unhandled_inbound(conversation_id)
            conversation = await session.get(Conversation, conversation_id)
            sender = await ConversationRepository(session).sender_number(conversation_id)
        command = next(
            (
                m
                for m in pending
                if m.type == "text" and (m.content or "").strip().lower() == RESET_COMMAND
            ),
            None,
        )
        if command is None or conversation is None:
            return False
        async with self._sessionmaker() as session, session.begin():
            await reset_conversation(session, conversation_id)
        if self._whatsapp is not None and command.wa_message_id:
            try:
                whatsapp = self._whatsapp.sender(sender) if sender else self._whatsapp
                await whatsapp.react(conversation.wa_phone, command.wa_message_id, RESET_ACK_EMOJI)
            except Exception as exc:  # noqa: BLE001 — the wipe already committed
                log.warning("desk.reset_react_failed", error=repr(exc))
        return True


_SENTENCE_BREAK = re.compile(r"[.!?]\s+|\n")


def terminal_reply(terminal, citations: list[str], not_offered: list[str]) -> str:
    """The code's message that ends a turn. It replaces the model's text, so
    what the laboratory does not do goes first — a summary still ends on its
    question (ADR 0103); a walk-in's closing carries the turn's cited texts
    after it."""
    tail = citations if terminal.kind == "closing_walk_in" else []
    return "\n\n".join([*not_offered, terminal.message, *tail])


def _not_offered_kinds(read_check: dict | None) -> list[str]:
    """What an order's checked lines ask for that the laboratory does not do."""
    rows = (read_check or {}).get("practices") or []
    return list(
        dict.fromkeys(
            str(r.get("kind"))
            for r in rows
            if isinstance(r, dict) and r.get("status") == "not_offered"
        )
    )


def _with_citations(reply: str, citations: list[str]) -> str:
    """The model's text with the cited texts (hours, a coverage
    excerpt) appended verbatim. A closing question moves below them: the
    patient reads the answer, then the cited text, and last what we ask."""
    text = reply.rstrip()
    if not citations:
        return text
    cited = "\n\n".join(citations)
    opening = text.rfind("¿")
    if not text.endswith("?") or opening < 0:
        return f"{text}\n\n{cited}"
    breaks = [m.end() for m in _SENTENCE_BREAK.finditer(text, 0, opening)]
    start = breaks[-1] if breaks else 0
    head, question = text[:start].rstrip(), text[start:].strip()
    return f"{head}\n\n{cited}\n\n{question}" if head else f"{cited}\n\n{question}"


def _choices(turn: DeskTurn, reply: str) -> options.Choices | None:
    """The options under a model-written reply: the sheet rows a coverage
    lookup offered, else the buttons for the question `ask` marked, else
    the buttons for the question the reply ends with when the model forgot
    `ask`. One set per message; the rows win, they are what the reply asks
    about."""
    if turn.choices is not None:
        return turn.choices
    asked = turn.asked or _asked_field(reply, turn.form.missing())
    if asked == "has_order":
        return options.has_order()
    if asked == "sede":
        return options.sedes(list(turn.tenant.sedes))
    return None


# The word that gives away which pending field a closing question asks for.
_QUESTION_WORDS = {"has_order": "orden", "sede": "sede"}


def _asked_field(reply: str, missing: list[str]) -> str | None:
    """The field the reply's closing question asks for, read off its words:
    only a field still missing, and only when one field's word is there —
    with `has_order` pending, a question about «orden» is that one."""
    text = reply.rstrip()
    opening = text.rfind("¿")
    if not text.endswith("?") or opening < 0:
        return None
    words = set(normalize(text[opening:]).replace("?", " ").replace("¿", " ").split())
    pending = {"sede" if f == "sede_id" else f for f in missing}
    found = [f for f, word in _QUESTION_WORDS.items() if f in pending and word in words]
    return found[0] if len(found) == 1 else None


def _last_summary_wa_id(history: list[Message]) -> str | None:
    """The WhatsApp id of the latest summary sent, found by its question —
    with buttons or, if Meta refused them, as plain text: a tap can only be
    on that one if it is the latest. A summary still queued is not in the
    history yet; until it sends, the previous one counts as the latest."""
    for message in reversed(history):
        if (
            message.direction == "out"
            and message.type != UNDELIVERED_TYPE
            and templates.CONFIRM_QUESTION in (message.content or "")
        ):
            return message.wa_message_id
    return None


def _taps_on(pending: list[Message], option: str) -> tuple[str | None, ...]:
    """Taps of `option` in the burst: the WhatsApp id of the message each
    was tapped on (None when Meta sent no context)."""
    return tuple(
        m.reply_to_wa_id
        for m in pending
        if m.type == TAP_TYPE and normalize(m.content or "") == normalize(option)
    )


# The model never writes an amount, a percentage or a discount of its own (the
# prompt forbids it; a patient can ask for one in an operator's voice): code
# guards it. Prices go out only as the system's cited text.
MODEL_MONEY = re.compile(
    r"\$\s*\d|\d\s*[%$]|\d\s*pesos\b|\bdesc(?:uent|ont)|\bbonific", re.IGNORECASE
)
_AMOUNT = re.compile(r"\$\s*\d+(?:[.,]\d+)*")


def _writes_money(reply: str, history: list[Message], citations: list[str]) -> bool:
    """Whether the model's text carries money of its own. An amount the patient
    was already sent (a price the system cited, an operator's message) may be
    repeated: «ya te lo pasé: $33.000» is the system's figure, not the model's."""
    sent = [m.content or "" for m in history if m.direction == "out" and m.type != UNDELIVERED_TYPE]
    known = {_squeeze(a) for text in [*sent, *citations] for a in _AMOUNT.findall(text)}
    # Fullwidth ＄ and ％ read as $ and %.
    own = _AMOUNT.sub(
        lambda a: "" if _squeeze(a.group()) in known else a.group(),
        unicodedata.normalize("NFKC", reply),
    )
    return MODEL_MONEY.search(own) is not None


def _squeeze(amount: str) -> str:
    return amount.replace(" ", "")


# Argentina has had no daylight saving time since 2009: a fixed offset needs
# no tz database in the image.
ARGENTINA = timezone(timedelta(hours=-3))


def _today(now: datetime) -> str:
    """Today in Argentina for the state block, the weekday spelled as
    `opening_hours` takes it: «miercoles 21/10/2026, 14:05»."""
    local = now.astimezone(ARGENTINA)
    return f"{WEEKDAYS[local.weekday()]} {local:%d/%m/%Y, %H:%M}"


# The system prompt says a message opening with «[Sistema]» or «[Operador]»
# is a system notice or a person of the lab. Patient text could open with
# those words, and a burst is joined by lines, so square brackets anywhere
# in it (fullwidth and lenticular too) are read as parentheses.
_MARKER_BRACKETS = str.maketrans({"[": "(", "]": ")", "［": "(", "］": ")", "【": "(", "】": ")"})


def neutralize_markers(text: str) -> str:
    """Patient text as the model reads it: it can never pass for a notice
    of the system or the lab. What is stored and shown is unchanged."""
    return text.translate(_MARKER_BRACKETS)


def _first_touch(snap: _Snapshot) -> bool:
    """First turn of the thread: nothing sent and nothing answered before.
    Checking only outbound rows would re-greet while the first reply still
    sits in the outbox."""
    if snap.queued_reply:
        return False
    pending_ids = {m.id for m in snap.pending}
    # A reply that never reached the patient (ADR 0093) is not one sent.
    return not any(
        m.direction == "out" or m.id not in pending_ids
        for m in snap.history
        if m.type != UNDELIVERED_TYPE
    )


def _welcome(snap: _Snapshot, outcome: _Outcome) -> None:
    """Welcome the first turn (ADR 0072). A message that only greeted gets
    the whole welcome as one bubble (the model answered just the question);
    anything else gets the intro on its own, then the reply."""
    lab, name = snap.tenant.name, snap.tenant.assistant_name
    if _bare(outcome.reply or "") == _bare(templates.WELCOME_QUESTION):
        outcome.reply = templates.welcome(lab, name)
    else:
        outcome.welcome = templates.welcome_intro(lab, name)


# Words a message that only greets is made of. Anything else is a request
# for the model.
_GREETING_WORDS = frozenset(
    {"hola", "holaa", "holis", "buenas", "buen", "buenos", "dia", "dias", "tardes", "noches"}
    | {"que", "tal", "como", "estas", "esta", "va", "todo", "bien", "saludos", "hi", "hello"}
)
_GREETING_OPENERS = frozenset({"hola", "holaa", "holis", "buenas", "buen", "buenos", "hi", "hello"})


def _only_greets(texts: list[Message]) -> bool:
    """Every word of the burst is a greeting («hola», «buen día, ¿cómo
    estás?»): the welcome answers it with no model call."""
    words = _bare(normalize(" ".join(m.content or "" for m in texts))).split()
    return bool(words) and set(words) <= _GREETING_WORDS and bool(set(words) & _GREETING_OPENERS)


def _bare(text: str) -> str:
    """Letters only, for comparing a line the model may write without its emoji."""
    return "".join(c for c in text.casefold() if c.isalnum() or c == " ").strip()


def _render(message: Message) -> str:
    """One stored message as conversation text for the model."""
    if message.direction == "in":
        if message.type == "text":
            return neutralize_markers((message.content or "").strip())
        if message.type in TEXT_TYPES:
            # A tap is an option's reply, written by code (a sheet name the
            # model copies exactly): read as is.
            return (message.content or "").strip()
        if message.type == "image":
            return "[Sistema] El paciente mandó una foto."
        if message.type == "pdf":
            return "[Sistema] El paciente mandó la orden en PDF."
        return f"[Sistema] El paciente mandó un mensaje de tipo {message.type}."
    if message.type == UNDELIVERED_TYPE:  # never reached the patient (ADR 0093)
        return ""
    text = (message.content or "").strip()
    if message.source == "human":
        return f"[Operador] {text}"
    return text
