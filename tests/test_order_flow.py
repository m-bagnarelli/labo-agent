"""F2/F3 order-photo flow against the real database. The post-extraction chain
is deterministic: coverage (ask/match) → sede (if undefined) → dni (if the
order lacks it, validated against LabWin) → closing ("acercate a [sede]").
Extraction, knowledge and the LabWin lookup are faked; the FSM, locks, context
updates, outbox and order persistence are real.

Since F3.1 the extraction outcome is durable: `InboundService.handle(photo)`
only enqueues the ack + an `order_extract` outbox item, and the outcome reply
arrives when the outbox worker processes it. Every photo-flow test therefore
drains the outbox (`drain(worker)`) after sending the photo to observe the
outcome — the exact shape the deployed pipeline runs in.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.config import Settings
from app.domain.conversation import ConversationState
from app.domain.order import OrderExtraction, OrderStatus
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, LabwinWrite, Order, OutboxItem
from app.providers.knowledge import CoverageEntry
from app.providers.labwin import LabWinError
from app.providers.llm import LLMReply
from app.providers.whatsapp import InboundMessage
from app.repositories.outbox import (
    OUTBOX_TYPE_LABWIN_CREATE,
    OUTBOX_TYPE_ORDER_EXTRACT,
    OUTBOX_TYPE_SEND_TEXT,
)
from app.repositories.tenants import TenantRepository
from app.services.extraction import ExtractionError
from app.services.gates import GateTables
from app.services.inbound import (
    CANDIDATE_UNRESOLVED_REPLY,
    ORDER_ACK_REPLY,
    ORDER_ASK_DNI,
    ORDER_ASK_SEDE,
    ORDER_CONFIRM_ASK,
    ORDER_CONFIRM_DECLINED,
    ORDER_CONFIRM_INVALID,
    ORDER_DNI_GIVE_UP,
    ORDER_DNI_INVALID,
    ORDER_GATES_FAILED_REPLY,
    ORDER_GATES_UNAVAILABLE_REPLY,
    ORDER_INVITE_REPLY,
    ORDER_NO_INSURER_ASK,
    ORDER_PARTICULAR_REPLY,
    ORDER_PIPELINE_FAILURE_REPLY,
    ORDER_RESEND_REPLY,
    ORDER_SEDE_GIVE_UP,
    ORDER_SEDE_INVALID,
    ORDER_UNREADABLE_REPLY,
    ORDER_WRITE_FAILED_REPLY,
    ORDER_WRITE_START_REPLY,
    InboundService,
)
from app.workers.outbox import OutboxWorker

OSDE_210 = CoverageEntry(
    name="OSDE 210",
    acronym="OSDE",
    conditions_text="*Cobertura completa*\n\n• Vitamina D con autorización",
    requires_authorization=True,
    order_validity_days=30,
)
OSDE_310 = CoverageEntry(name="OSDE 310", acronym="OSDE", conditions_text="Condiciones 310")


class FakeLLM:
    async def converse(self, system, history, user_message, **kwargs) -> LLMReply:
        return LLMReply(intent="consulta_general", reply_text="Respuesta de prueba")


class FakeWhatsApp:
    """The worker sends the ack and outcome replies through this fake; sends
    are recorded per test, so assertions stay isolated across tests."""

    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    async def send_text(self, to: str, body: str) -> str:
        self.sent.append((to, body))
        return f"wamid.out.{len(self.sent)}"


class FakeKnowledge:
    def __init__(self, entries=()):
        self.entries = list(entries)

    async def list_insurers(self):
        return [e.name for e in self.entries]

    async def list_coverage(self):
        return self.entries

    async def get_coverage(self, query):
        return None


class FakeExtractionService:
    """Phase A of the durable pipeline, faked: returns a canned extraction (or
    raises) and records calls."""

    def __init__(
        self,
        extraction: OrderExtraction | None = None,
        error: Exception | None = None,
        side_effect=None,
    ):
        self.extraction = extraction or OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN CARLOS",
            document_number="30123456",
            insurer_name="OSDE 210",
            practices=[{"name": "Glucemia (GLU)", "abbreviation": "GLU"}],
        )
        self.error = error
        self.side_effect = side_effect
        self.calls: list[dict] = []

    async def extract_photo(self, **kwargs) -> OrderExtraction:
        self.calls.append(kwargs)
        if self.side_effect is not None:
            await self.side_effect()
        if self.error is not None:
            raise self.error
        return self.extraction


SEDES = [
    SedeConfig(
        id="centro",
        name="Sede Centro",
        labwin_base_url="http://mock",
        opening_hours="Lunes a viernes de 7 a 12",
    ),
    SedeConfig(
        id="norte",
        name="Sede Norte",
        labwin_base_url="http://mock",
        opening_hours="Lunes a viernes de 7:30 a 11:30",
    ),
    SedeConfig(
        id="sur",
        name="Sede Sur",
        labwin_base_url="http://mock",
        opening_hours="Lunes a viernes de 7 a 10:30",
    ),
]


@pytest.fixture
async def seeded(db_sessionmaker):
    phone_number_id = f"PHONE_{uuid.uuid4().hex[:8]}"
    config = TenantConfig(
        id=f"lab-{uuid.uuid4().hex[:8]}",
        name="Laboratorio de prueba",
        wa_phone_number_id=phone_number_id,
        sedes=SEDES,
    )
    async with db_sessionmaker() as session, session.begin():
        await TenantRepository(session).sync_from_config(config)
    return phone_number_id, config


def make_service(
    db_sessionmaker,
    config,
    knowledge=None,
    extraction=None,
    patient_lookup=None,
    gates_reader=None,
    write_order=None,
) -> InboundService:
    return InboundService(
        db_sessionmaker,
        llm=FakeLLM(),
        knowledge=knowledge,
        tenants_by_slug={config.id: config},
        extraction=extraction,
        patient_lookup=patient_lookup or (lambda ts, sid, dni: "ok"),
        gates_reader=gates_reader,
        write_order=write_order,
    )


def make_worker(db_sessionmaker, service, *, dry_run=True) -> OutboxWorker:
    return OutboxWorker(
        db_sessionmaker,
        Settings(_env_file=None, dry_run=dry_run),
        FakeWhatsApp(),
        inbound=service,
    )


def run_order_flow(db_sessionmaker, config, extraction, knowledge=None, *, dry_run=True, **kwargs):
    """A service plus the outbox worker bound to it — the deployed shape since
    F3.1, where extraction outcomes arrive through the durable outbox. `dry_run`
    goes to the worker (F3.3: True = write path logged, not executed)."""
    service = make_service(
        db_sessionmaker,
        config,
        knowledge=knowledge or FakeKnowledge([OSDE_210]),
        extraction=extraction,
        **kwargs,
    )
    return service, make_worker(db_sessionmaker, service, dry_run=dry_run)


async def drain(worker: OutboxWorker) -> None:
    """Process every due item, including slow `order_extract` ones whose
    outcome is enqueued inside the same run."""
    await worker.run_once(batch_size=100)


def fresh_phone() -> str:
    return f"54911{uuid.uuid4().int % 10**8:08d}"


def photo(phone_number_id, phone) -> InboundMessage:
    return InboundMessage(
        wa_message_id=f"wamid.{uuid.uuid4().hex}",
        from_phone=phone,
        phone_number_id=phone_number_id,
        type="image",
        media_id=f"media-{uuid.uuid4().hex[:8]}",
    )


def text(phone_number_id, phone, body: str) -> InboundMessage:
    return InboundMessage(
        wa_message_id=f"wamid.{uuid.uuid4().hex}",
        from_phone=phone,
        phone_number_id=phone_number_id,
        type="text",
        text=body,
    )


async def get_conversation(db_sessionmaker, phone) -> Conversation:
    async with db_sessionmaker() as session:
        return (
            await session.execute(select(Conversation).where(Conversation.wa_phone == phone))
        ).scalar_one()


async def set_state(db_sessionmaker, conversation_id, state: ConversationState):
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        conversation.state = state.value


async def set_context(db_sessionmaker, conversation_id, updates: dict):
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        merged = dict(conversation.context or {})
        merged.update(updates)
        conversation.context = merged


async def outbox_bodies(db_sessionmaker, conversation_id) -> list[str]:
    """The patient-facing texts enqueued for this conversation, in order. The
    durable `order_extract` items carry no body and are skipped."""
    async with db_sessionmaker() as session:
        items = (
            await session.execute(
                select(OutboxItem)
                .where(OutboxItem.payload["conversation_id"].astext == str(conversation_id))
                .order_by(OutboxItem.id)
            )
        ).scalars()
        return [item.payload["body"] for item in items if item.type == OUTBOX_TYPE_SEND_TEXT]


async def outbox_items(db_sessionmaker, conversation_id) -> list[OutboxItem]:
    async with db_sessionmaker() as session:
        return list(
            (
                await session.execute(
                    select(OutboxItem)
                    .where(OutboxItem.payload["conversation_id"].astext == str(conversation_id))
                    .order_by(OutboxItem.id)
                )
            ).scalars()
        )


async def stored_orders(db_sessionmaker, conversation_id) -> list[Order]:
    async with db_sessionmaker() as session:
        return list(
            (
                await session.execute(select(Order).where(Order.conversation_id == conversation_id))
            ).scalars()
        )


# -- main happy path ----------------------------------------------------------


async def test_known_insurer_full_flow_to_closing(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        patient_lookup=lambda ts, sid, dni: "ok",
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "en la del centro"))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies[0] == ORDER_ACK_REPLY
    assert bodies[1] == ORDER_ASK_SEDE.format(sedes="Sede Centro, Sede Norte, Sede Sur")
    closing = bodies[2]
    assert "quedó registrada en **Sede Centro**" in closing
    assert "Te confirmo la cobertura: **OSDE 210**" in closing
    assert "*Cobertura completa*\n\n• Vitamina D con autorización" in closing  # verbatim
    assert "Requiere autorización previa." in closing
    assert "Vigencia de la orden: 30 días." in closing
    assert "Te esperamos de Lunes a viernes de 7 a 12." in closing
    assert "acercate" in closing.lower()
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value
    assert conversation.context["order_sede_id"] == "centro"
    assert conversation.context["order_patient_status"] == "ok"


async def test_closing_never_recites_patient_data(db_sessionmaker, seeded):
    """Mariano: after interpreting the order, don't dump the whole read back.
    The closing says what the patient needs, not what the bot read."""
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN CARLOS",
            document_number="30123456",
            insurer_name="OSDE 210",
            practices=[
                {"name": "Glucemia (GLU)", "abbreviation": "GLU"},
                {"name": "Hemograma completo", "abbreviation": "HEMO"},
            ],
        )
    )
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "sur"))

    conversation = await get_conversation(db_sessionmaker, phone)
    closing = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "PÉREZ" not in closing and "30123456" not in closing
    assert "Glucemia" not in closing and "Hemograma" not in closing


async def test_photo_with_sede_already_set_goes_straight_to_dni_or_closing(db_sessionmaker, seeded):
    """If the conversation already knows the sede (context), it is not asked."""
    phone_number_id, config = seeded
    phone = fresh_phone()
    service, worker = run_order_flow(db_sessionmaker, config, FakeExtractionService())

    # Establish the conversation and remember the sede before the photo.
    await service.handle(text(phone_number_id, phone, "hola"))
    conversation = await get_conversation(db_sessionmaker, phone)
    await set_context(db_sessionmaker, conversation.id, {"order_sede_id": "norte"})

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert ORDER_ASK_SEDE.format(sedes="Sede Centro, Sede Norte, Sede Sur") not in bodies
    closing = bodies[-1]
    assert "quedó registrada en **Sede Norte**" in closing


# -- no insurer (particular path) ---------------------------------------------


async def test_order_without_insurer_asks_then_particular_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="X",
            document_number="30123456",
            insurer_name=None,
        )
    )
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_NO_INSURER_ASK
    assert conversation.state == ConversationState.VERIFICANDO_COBERTURA.value

    await service.handle(text(phone_number_id, phone, "no tengo, soy particular"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_PARTICULAR_REPLY
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_order_without_insurer_matches_one_the_patient_names(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="X",
            document_number="30123456",
            insurer_name=None,
        )
    )
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "tengo OSDE 310"))
    await service.handle(text(phone_number_id, phone, "centro"))

    conversation = await get_conversation(db_sessionmaker, phone)
    closing = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "Te confirmo la cobertura: **OSDE 310**" in closing
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value


# -- missing dni --------------------------------------------------------------


async def test_order_without_dni_asks_then_closes(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN",
            document_number=None,
            insurer_name="OSDE 210",
        )
    )
    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        extraction,
        patient_lookup=lambda ts, sid, dni: "new",
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_ASK_SEDE.format(
        sedes="Sede Centro, Sede Norte, Sede Sur"
    )

    await service.handle(text(phone_number_id, phone, "la del sur"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_ASK_DNI
    assert conversation.state == ConversationState.PIDIENDO_DATOS.value

    await service.handle(text(phone_number_id, phone, "mi dni es 30.123.456"))
    conversation = await get_conversation(db_sessionmaker, phone)
    closing = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "quedó registrada en **Sede Sur**" in closing
    assert conversation.context["order_patient_status"] == "new"
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value


async def test_bad_dni_twice_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="X",
            document_number=None,
            insurer_name="OSDE 210",
        )
    )
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del norte"))
    await service.handle(text(phone_number_id, phone, "no me acuerdo"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_DNI_INVALID

    await service.handle(text(phone_number_id, phone, "mmm"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_DNI_GIVE_UP
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


# -- ambiguity ----------------------------------------------------------------


async def test_ambiguous_insurer_then_sede_then_closing(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="X",
            document_number="30123456",
            insurer_name="OSDE",
        )
    )
    service, worker = run_order_flow(
        db_sessionmaker, config, extraction, knowledge=FakeKnowledge([OSDE_210, OSDE_310])
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    question = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "OSDE 210" in question and "OSDE 310" in question
    assert conversation.state == ConversationState.VERIFICANDO_COBERTURA.value

    await service.handle(text(phone_number_id, phone, "osde 310"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_ASK_SEDE.format(
        sedes="Sede Centro, Sede Norte, Sede Sur"
    )

    await service.handle(text(phone_number_id, phone, "centro"))
    conversation = await get_conversation(db_sessionmaker, phone)
    closing = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "Te confirmo la cobertura: **OSDE 310**" in closing
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value
    assert conversation.context["pending_insurer_candidates"] == []


async def test_unresolved_candidate_reply_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="X",
            document_number="30123456",
            insurer_name="OSDE",
        )
    )
    service, worker = run_order_flow(
        db_sessionmaker, config, extraction, knowledge=FakeKnowledge([OSDE_210, OSDE_310])
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "no te entendí"))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == CANDIDATE_UNRESOLVED_REPLY
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


# -- unknown / failures -------------------------------------------------------


async def test_unknown_insurer_derives_without_inventing_coverage(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="X",
            document_number="30123456",
            insurer_name="PREPAGA INEXISTENTE",
        )
    )
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    body = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "no la tengo registrada" in body
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_not_an_order_asks_for_a_retake_then_derives_on_second_failure(
    db_sessionmaker, seeded
):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(extraction=OrderExtraction(is_medical_order=False))
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [
        ORDER_ACK_REPLY,
        ORDER_RESEND_REPLY,
    ]
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value
    assert conversation.context["order_photo_attempts"] == 1

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_UNREADABLE_REPLY
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert conversation.context["order_photo_attempts"] == 0


async def test_pipeline_failure_derives_and_marks_item_done(db_sessionmaker, seeded):
    """A pipeline failure derives to a human with the fixed message, and the
    `order_extract` item is finished (not stuck pending forever)."""
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(error=ExtractionError("meta download failed"))
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [
        ORDER_ACK_REPLY,
        ORDER_PIPELINE_FAILURE_REPLY,
    ]
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value

    items = [
        i
        for i in await outbox_items(db_sessionmaker, conversation.id)
        if i.type == OUTBOX_TYPE_ORDER_EXTRACT
    ]
    assert len(items) == 1
    assert items[0].status == "done"


async def test_bad_sede_twice_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service, worker = run_order_flow(db_sessionmaker, config, FakeExtractionService())

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "no sé"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_SEDE_INVALID.format(
        sedes="Sede Centro, Sede Norte, Sede Sur"
    )

    await service.handle(text(phone_number_id, phone, "otra vez no sé"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_SEDE_GIVE_UP
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


# -- races and control --------------------------------------------------------


async def test_operator_takeover_during_extraction_discards_outcome(db_sessionmaker, seeded):
    """The ADR 0005 race, one beat later and durable: control taken while the
    pipeline runs must discard the outcome (the agent stays silent) and the
    outbox item must still be finished."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def takeover():
        conversation = await get_conversation(db_sessionmaker, phone)
        await set_state(db_sessionmaker, conversation.id, ConversationState.CONTROLADO_POR_HUMANO)

    extraction = FakeExtractionService(side_effect=takeover)
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    assert await service.handle(photo(phone_number_id, phone)) is True
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [ORDER_ACK_REPLY]
    assert conversation.state == ConversationState.CONTROLADO_POR_HUMANO.value

    items = [
        i
        for i in await outbox_items(db_sessionmaker, conversation.id)
        if i.type == OUTBOX_TYPE_ORDER_EXTRACT
    ]
    assert len(items) == 1
    assert items[0].status == "done"


async def test_photo_during_disambiguation_restarts_extraction(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="X",
            document_number="30123456",
            insurer_name="OSDE",
        )
    )
    service, worker = run_order_flow(
        db_sessionmaker, config, extraction, knowledge=FakeKnowledge([OSDE_210, OSDE_310])
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.VERIFICANDO_COBERTURA.value

    extraction.extraction = OrderExtraction(
        is_medical_order=True,
        patient_full_name="X",
        document_number="30123456",
        insurer_name="OSDE 210",
    )
    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))

    conversation = await get_conversation(db_sessionmaker, phone)
    closing = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "Te confirmo la cobertura: **OSDE 210**" in closing
    assert conversation.context["pending_insurer_candidates"] == []


async def test_image_under_human_control_stays_silent(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service, _ = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(text(phone_number_id, phone, "hola"))  # creates the conversation
    conversation = await get_conversation(db_sessionmaker, phone)
    await set_state(db_sessionmaker, conversation.id, ConversationState.CONTROLADO_POR_HUMANO)
    baseline = await outbox_bodies(db_sessionmaker, conversation.id)

    assert await service.handle(photo(phone_number_id, phone)) is True

    assert extraction.calls == []
    assert await outbox_bodies(db_sessionmaker, conversation.id) == baseline


# -- order persistence (F3.1 durable) -----------------------------------------


async def test_outcome_persists_exactly_one_order_keyed_by_message(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    orders = await stored_orders(db_sessionmaker, conversation.id)
    assert len(orders) == 1
    order = orders[0]
    assert order.wa_message_id == extraction.calls[0]["wa_message_id"]
    assert order.extraction == extraction.extraction.model_dump()
    assert order.status == OrderStatus.EXTRACTED.value


async def test_two_photos_create_two_distinct_orders(db_sessionmaker, seeded):
    """A second photo of a second order is a *different* message and must be a
    different order row — idempotency is scoped to the wa_message_id."""
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service, worker = run_order_flow(db_sessionmaker, config, extraction)

    first = photo(phone_number_id, phone)
    second = photo(phone_number_id, phone)
    await service.handle(first)
    await drain(worker)
    await service.handle(second)
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    orders = await stored_orders(db_sessionmaker, conversation.id)
    assert len(orders) == 2
    assert {o.wa_message_id for o in orders} == {first.wa_message_id, second.wa_message_id}


# -- gates (F3.2) -------------------------------------------------------------


OSDE_210_CODED = CoverageEntry(
    name="OSDE 210",
    acronym="OSDE",
    labwin_code="210",
    conditions_text="*Cobertura completa*",
    requires_authorization=True,
)
GATE_NOMEN = [{"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": "660006", "Precio": "3200"}]
GATE_OBRASOC = [
    {"Numero": "1", "Nombre": "PARTICULAR"},
    {"Numero": "210", "Nombre": "OBRA SOCIAL DEL PERSONAL RURAL"},
]
GATE_MEDICOS = [{"Numero": "1", "Nombre": "PARTICULAR"}]


async def test_gates_pass_persist_validated_data_and_continue(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(nomen=GATE_NOMEN, obrasoc=GATE_OBRASOC, medicos=GATE_MEDICOS)

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies == [
        ORDER_ACK_REPLY,
        ORDER_ASK_SEDE.format(sedes="Sede Centro, Sede Norte, Sede Sur"),
    ]
    assert conversation.state == ConversationState.CONFIRMACION_PACIENTE.value

    orders = await stored_orders(db_sessionmaker, conversation.id)
    assert len(orders) == 1
    validated = orders[0].validated_data
    assert validated["mutual"]["obrasoc_numero"] == "210"
    assert validated["practices"][0]["codigo"] == "660006"
    assert validated["report"] == []


async def test_gates_critical_derives_and_records_the_finding(db_sessionmaker, seeded):
    """A practice LabWin does not know blocks the flow before any write."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(nomen=[], obrasoc=GATE_OBRASOC, medicos=GATE_MEDICOS)

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == (ORDER_GATES_FAILED_REPLY)

    orders = await stored_orders(db_sessionmaker, conversation.id)
    assert len(orders) == 1
    assert any(
        f["item"] == "practice" and f["level"] == "critical"
        for f in orders[0].validated_data["report"]
    )


async def test_gates_unavailable_derives(db_sessionmaker, seeded):
    """LabWin gate tables unreachable: derive rather than write unvalidated."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return None

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == (
        ORDER_GATES_UNAVAILABLE_REPLY
    )


# -- invitation (F2.3) --------------------------------------------------------


async def test_order_announcement_invites_photo_and_waits(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service, _ = run_order_flow(db_sessionmaker, config, extraction)

    assert (
        await service.handle(
            text(phone_number_id, phone, "Hola tengo una orden para hacerme unos análisis")
        )
        is True
    )

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.ESPERANDO_ORDEN.value
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [ORDER_INVITE_REPLY]
    assert extraction.calls == []  # no photo yet


async def test_photo_after_invitation_flows(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service, worker = run_order_flow(db_sessionmaker, config, FakeExtractionService())

    await service.handle(text(phone_number_id, phone, "tengo una orden"))
    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "centro"))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies[0] == ORDER_INVITE_REPLY
    assert bodies[1] == ORDER_ACK_REPLY
    assert "quedó registrada en **Sede Centro**" in bodies[-1]
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value


async def test_text_while_waiting_for_photo_returns_to_general_chat(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service, _ = run_order_flow(db_sessionmaker, config, FakeExtractionService())

    await service.handle(text(phone_number_id, phone, "tengo una orden"))
    await service.handle(text(phone_number_id, phone, "bueno, la mando en un rato"))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies == [ORDER_INVITE_REPLY, "Respuesta de prueba"]
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value


async def test_plain_query_is_not_hijacked(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service, _ = run_order_flow(db_sessionmaker, config, FakeExtractionService())

    await service.handle(text(phone_number_id, phone, "¿atienden el sábado?"))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value
    assert await outbox_bodies(db_sessionmaker, conversation.id) == ["Respuesta de prueba"]


# -- write path (F3.3) ---------------------------------------------------------


async def stored_audits(db_sessionmaker, conversation_id) -> list[LabwinWrite]:
    async with db_sessionmaker() as session:
        return list(
            (
                await session.execute(
                    select(LabwinWrite).where(
                        LabwinWrite.order_id.in_(
                            select(Order.id).where(Order.conversation_id == conversation_id)
                        )
                    )
                )
            ).scalars()
        )


async def test_confirmation_ask_after_flow_then_yes_creates_order(db_sessionmaker, seeded):
    """F3.3: instead of closing right away, the flow asks for a write
    confirmation; 'sí' enqueues the durable write and the worker replies with
    the protocol number, persisting the audit and updating the order."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": "660006"}],
            obrasoc=[
                {"Numero": "1", "Nombre": "PARTICULAR"},
                {"Numero": "210", "Nombre": "OBRA SOCIAL DEL PERSONAL RURAL"},
            ],
            medicos=[{"Numero": "1", "Nombre": "PARTICULAR"}],
        )

    async def write_order(tenant_slug, sede_id, payload, tipo_doc, hclin):
        assert tipo_doc == "0" and hclin == "30123456"
        assert payload["Mutual"] == "210"
        assert payload["Determinaciones"][0]["Abrev"] == "GLU"
        return {"Numero": "26127", "Sucursal": "0", "Suc_Numero": "0"}

    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN CARLOS",
            document_number="30123456",
            insurer_name="OSDE 210",
            practices=[{"name": "Glucemia (GLU)", "abbreviation": "GLU"}],
        )
    )
    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        extraction,
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
        write_order=write_order,
        dry_run=False,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies[-1] == ORDER_CONFIRM_ASK
    assert conversation.state == ConversationState.CONFIRMACION_PACIENTE.value

    await service.handle(text(phone_number_id, phone, "sí"))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies[-2] == ORDER_WRITE_START_REPLY
    assert "con el número **26127**" in bodies[-1]
    assert conversation.state == ConversationState.CONFIRMADA.value

    orders = await stored_orders(db_sessionmaker, conversation.id)
    assert len(orders) == 1
    assert orders[0].labwin_numero == "26127"
    assert orders[0].status == OrderStatus.LOADED.value

    audits = await stored_audits(db_sessionmaker, conversation.id)
    assert len(audits) == 1
    assert audits[0].status == "success"
    assert audits[0].endpoint == "/Pacientes"
    assert audits[0].payload["Mutual"] == "210"


async def test_confirmation_no_derives_to_human(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA"}],
            obrasoc=[{"Numero": "210", "Nombre": "X"}],
            medicos=[{"Numero": "1", "Nombre": "PARTICULAR"}],
        )

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
        write_order=lambda *a, **k: {"Numero": "9", "Sucursal": "0"},
        dry_run=False,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))
    await service.handle(text(phone_number_id, phone, "no, gracias"))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies[-1] == ORDER_CONFIRM_DECLINED
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert await stored_audits(db_sessionmaker, conversation.id) == []


async def test_confirmation_unclear_twice_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA"}],
            obrasoc=[{"Numero": "210", "Nombre": "X"}],
            medicos=[{"Numero": "1", "Nombre": "PARTICULAR"}],
        )

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
        write_order=lambda *a, **k: {"Numero": "9", "Sucursal": "0"},
        dry_run=False,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))
    await service.handle(text(phone_number_id, phone, "que?"))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_CONFIRM_INVALID

    await service.handle(text(phone_number_id, phone, "e?"))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_write_failure_derives_and_audits_failed(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA"}],
            obrasoc=[{"Numero": "210", "Nombre": "X"}],
            medicos=[{"Numero": "1", "Nombre": "PARTICULAR"}],
        )

    async def broken_write(*args, **kwargs):
        raise RuntimeError("labwin down")

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
        write_order=broken_write,
        dry_run=False,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))
    await service.handle(text(phone_number_id, phone, "sí"))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies[-1] == ORDER_WRITE_FAILED_REPLY
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value

    orders = await stored_orders(db_sessionmaker, conversation.id)
    assert orders[0].status == OrderStatus.FAILED.value
    audits = await stored_audits(db_sessionmaker, conversation.id)
    assert len(audits) == 1
    assert audits[0].status == "failed"


async def test_dry_run_write_audits_and_closes_without_number(db_sessionmaker, seeded):
    """DRY_RUN (CLAUDE.md §2.7): the write is logged, never executed; the
    closing goes out without a protocol number (Mariano's call)."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA"}],
            obrasoc=[{"Numero": "210", "Nombre": "X"}],
            medicos=[{"Numero": "1", "Nombre": "PARTICULAR"}],
        )

    called = []

    async def spy_write(*args, **kwargs):
        called.append(args)
        return {"Numero": "26127", "Sucursal": "0"}

    service = make_service(
        db_sessionmaker,
        config,
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        extraction=FakeExtractionService(),
        gates_reader=reader,
        write_order=spy_write,
    )
    worker = make_worker(db_sessionmaker, service, dry_run=True)

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))
    await service.handle(text(phone_number_id, phone, "sí"))
    await drain(worker)

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert called == []  # the external write never happened
    assert "número" not in bodies[-1]  # same closing, no protocol number
    assert conversation.state == ConversationState.CONFIRMADA.value

    audits = await stored_audits(db_sessionmaker, conversation.id)
    assert len(audits) == 1
    assert audits[0].status == "dry_run"
    orders = await stored_orders(db_sessionmaker, conversation.id)
    assert orders[0].labwin_numero is None


async def test_outbox_item_labwin_create_is_claimed_as_slow(db_sessionmaker, seeded):
    """The durable write is a slow item: the worker processes it outside the
    claim transaction (ADR 0005) and marks it done after the outcome."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA"}],
            obrasoc=[{"Numero": "210", "Nombre": "X"}],
            medicos=[{"Numero": "1", "Nombre": "PARTICULAR"}],
        )

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
        write_order=lambda *a, **k: {"Numero": "7", "Sucursal": "0"},
        dry_run=False,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))
    await service.handle(text(phone_number_id, phone, "sí"))

    conversation = await get_conversation(db_sessionmaker, phone)
    items = [
        i
        for i in await outbox_items(db_sessionmaker, conversation.id)
        if i.type == OUTBOX_TYPE_LABWIN_CREATE
    ]
    assert len(items) == 1
    assert items[0].status == "pending"

    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    items = [
        i
        for i in await outbox_items(db_sessionmaker, conversation.id)
        if i.type == OUTBOX_TYPE_LABWIN_CREATE
    ]
    assert items[0].status == "done"
    assert conversation.state == ConversationState.CONFIRMADA.value


async def test_retryable_write_error_is_retried_and_then_succeeds(db_sessionmaker, seeded):
    """No blind retry (roadmap): a transient LabWin error leaves the item
    pending for a backoff retry instead of deriving; the retry succeeds."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def reader(tenant_slug):
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA"}],
            obrasoc=[{"Numero": "210", "Nombre": "X"}],
            medicos=[{"Numero": "1", "Nombre": "PARTICULAR"}],
        )

    attempts = 0

    async def flaky_write(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise LabWinError("labwin unreachable", retryable=True)
        return {"Numero": "26127", "Sucursal": "0"}

    service, worker = run_order_flow(
        db_sessionmaker,
        config,
        FakeExtractionService(),
        knowledge=FakeKnowledge([OSDE_210_CODED]),
        gates_reader=reader,
        write_order=flaky_write,
        dry_run=False,
    )

    await service.handle(photo(phone_number_id, phone))
    await drain(worker)
    await service.handle(text(phone_number_id, phone, "la del centro"))
    await service.handle(text(phone_number_id, phone, "sí"))

    conversation = await get_conversation(db_sessionmaker, phone)
    items = [
        i
        for i in await outbox_items(db_sessionmaker, conversation.id)
        if i.type == OUTBOX_TYPE_LABWIN_CREATE
    ]
    assert items[0].status == "pending"  # first attempt failed, retried later
    assert attempts == 1

    # The backoff scheduled the retry in the future; bring it due so the next
    # drain claims it (the outbox contract under test is the retry itself).
    async with db_sessionmaker() as session, session.begin():
        item = await session.get(OutboxItem, items[0].id)
        item.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)

    await drain(worker)
    conversation = await get_conversation(db_sessionmaker, phone)
    items = [
        i
        for i in await outbox_items(db_sessionmaker, conversation.id)
        if i.type == OUTBOX_TYPE_LABWIN_CREATE
    ]
    assert items[0].status == "done"
    assert conversation.state == ConversationState.CONFIRMADA.value
    assert attempts == 2
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert "con el número **26127**" in bodies[-1]
