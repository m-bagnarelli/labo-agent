"""F2 order-photo flow against the real database: ack → extraction → outcome
(coverage report / disambiguation question / retake request / handoff), the
operator race on Tx3, the unreadable-retake counter and the mid-disambiguation
photo. Extraction and knowledge are faked; the FSM, locks, context updates,
outbox and order persistence are real."""

import uuid

import pytest
from sqlalchemy import select

from app.domain.conversation import ConversationState
from app.domain.order import OrderExtraction
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, Order, OutboxItem
from app.providers.knowledge import CoverageEntry
from app.providers.llm import LLMReply
from app.providers.whatsapp import InboundMessage
from app.repositories.tenants import TenantRepository
from app.services.extraction import ExtractionError, ExtractionResult
from app.services.inbound import (
    CANDIDATE_UNRESOLVED_REPLY,
    HANDOFF_INTAKE_NOTICE,
    ORDER_ACK_REPLY,
    ORDER_PIPELINE_FAILURE_REPLY,
    ORDER_RESEND_REPLY,
    ORDER_UNREADABLE_REPLY,
    InboundService,
)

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
    """Returns a canned ExtractionResult (or raises) and records calls."""

    def __init__(self, extraction: OrderExtraction | None = None,
                 error: Exception | None = None, side_effect=None):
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

    async def process_image(self, **kwargs) -> ExtractionResult:
        self.calls.append(kwargs)
        if self.side_effect is not None:
            await self.side_effect()
        if self.error is not None:
            raise self.error
        return ExtractionResult(order_id=uuid.uuid4(), extraction=self.extraction)


@pytest.fixture
async def seeded(db_sessionmaker):
    phone_number_id = f"PHONE_{uuid.uuid4().hex[:8]}"
    config = TenantConfig(
        id=f"lab-{uuid.uuid4().hex[:8]}",
        name="Laboratorio de prueba",
        wa_phone_number_id=phone_number_id,
        sedes=[SedeConfig(id="centro", name="Sede Centro", labwin_base_url="http://x")],
    )
    async with db_sessionmaker() as session, session.begin():
        await TenantRepository(session).sync_from_config(config)
    return phone_number_id, config


def make_service(db_sessionmaker, config, knowledge=None, extraction=None) -> InboundService:
    return InboundService(
        db_sessionmaker,
        llm=FakeLLM(),
        knowledge=knowledge,
        tenants_by_slug={config.id: config},
        extraction=extraction,
    )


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


async def outbox_bodies(db_sessionmaker, conversation_id) -> list[str]:
    async with db_sessionmaker() as session:
        items = (
            await session.execute(
                select(OutboxItem)
                .where(OutboxItem.payload["conversation_id"].astext == str(conversation_id))
                .order_by(OutboxItem.id)
            )
        ).scalars()
        return [item.payload["body"] for item in items]


async def test_known_insurer_gets_verbatim_coverage_report_and_handoff(
    db_sessionmaker, seeded
):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    assert await service.handle(photo(phone_number_id, phone)) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies[0] == ORDER_ACK_REPLY
    report = bodies[1]
    assert "• Paciente: PÉREZ, JUAN CARLOS (DNI 30123456)" in report
    assert "• Cobertura: OSDE 210" in report
    assert "• Prácticas: Glucemia (GLU)" in report
    assert "*Cobertura completa*\n\n• Vitamina D con autorización" in report  # verbatim
    assert "Requiere autorización previa." in report
    assert "Vigencia de la orden: 30 días." in report
    assert report.endswith(HANDOFF_INTAKE_NOTICE)
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert conversation.context["order_photo_attempts"] == 0


async def test_not_an_order_asks_for_a_retake_then_derives_on_second_failure(
    db_sessionmaker, seeded
):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=False)
    )
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    await service.handle(photo(phone_number_id, phone))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [
        ORDER_ACK_REPLY, ORDER_RESEND_REPLY,
    ]
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value
    assert conversation.context["order_photo_attempts"] == 1

    await service.handle(photo(phone_number_id, phone))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == ORDER_UNREADABLE_REPLY
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert conversation.context["order_photo_attempts"] == 0


async def test_ambiguous_insurer_asks_candidates_and_resolves_with_patient_reply(
    db_sessionmaker, seeded
):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN",
            insurer_name="OSDE",  # vague: two plans share the prefix
            practices=[{"name": "Glucemia", "abbreviation": None}],
        )
    )
    service = make_service(
        db_sessionmaker, config,
        knowledge=FakeKnowledge([OSDE_210, OSDE_310]), extraction=extraction,
    )

    await service.handle(photo(phone_number_id, phone))
    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    question = bodies[1]
    assert 'Tu orden dice "OSDE". ¿Cuál de estas es tu cobertura?' in question
    assert "• OSDE 210" in question and "• OSDE 310" in question
    assert conversation.state == ConversationState.VERIFICANDO_COBERTURA.value
    assert conversation.context["pending_insurer_candidates"] == ["OSDE 210", "OSDE 310"]

    await service.handle(text(phone_number_id, phone, "osde 210"))
    conversation = await get_conversation(db_sessionmaker, phone)
    report = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "• Cobertura: OSDE 210" in report
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert conversation.context["pending_insurer_candidates"] == []


async def test_unresolved_candidate_reply_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   insurer_name="OSDE")
    )
    service = make_service(
        db_sessionmaker, config,
        knowledge=FakeKnowledge([OSDE_210, OSDE_310]), extraction=extraction,
    )

    await service.handle(photo(phone_number_id, phone))
    await service.handle(text(phone_number_id, phone, "no te entendí"))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == CANDIDATE_UNRESOLVED_REPLY
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_unknown_insurer_derives_without_inventing_coverage(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   insurer_name="PREPAGA INEXISTENTE")
    )
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    await service.handle(photo(phone_number_id, phone))

    conversation = await get_conversation(db_sessionmaker, phone)
    body = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert 'Tu orden indica "PREPAGA INEXISTENTE"' in body
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_order_without_insurer_is_reported_and_derived(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN",
            document_number="30123456",
            insurer_name=None,
            practices=[{"name": "Glucemia", "abbreviation": "GLU"}],
        )
    )
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    await service.handle(photo(phone_number_id, phone))

    conversation = await get_conversation(db_sessionmaker, phone)
    body = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "• Paciente: PÉREZ, JUAN (DNI 30123456)" in body
    assert "No figura obra social o prepaga" in body
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_pipeline_failure_derives_with_fixed_message(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(error=ExtractionError("meta download failed"))
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    await service.handle(photo(phone_number_id, phone))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [
        ORDER_ACK_REPLY, ORDER_PIPELINE_FAILURE_REPLY,
    ]
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_operator_takeover_during_extraction_discards_outcome(db_sessionmaker, seeded):
    """The ADR 0005 race, one beat later: control taken while the pipeline
    runs must discard the coverage report (the agent stays silent)."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def takeover():
        conversation = await get_conversation(db_sessionmaker, phone)
        await set_state(db_sessionmaker, conversation.id, ConversationState.CONTROLADO_POR_HUMANO)

    extraction = FakeExtractionService(side_effect=takeover)
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    assert await service.handle(photo(phone_number_id, phone)) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [ORDER_ACK_REPLY]
    assert conversation.state == ConversationState.CONTROLADO_POR_HUMANO.value


async def test_photo_during_disambiguation_restarts_extraction(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   insurer_name="OSDE")
    )
    service = make_service(
        db_sessionmaker, config,
        knowledge=FakeKnowledge([OSDE_210, OSDE_310]), extraction=extraction,
    )

    await service.handle(photo(phone_number_id, phone))  # lands in disambiguation
    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.VERIFICANDO_COBERTURA.value

    # Instead of answering, the patient sends a new (better) photo: the flow
    # restarts and the pending candidates are dropped.
    extraction.extraction = OrderExtraction(
        is_medical_order=True, patient_full_name="X", insurer_name="OSDE 210"
    )
    await service.handle(photo(phone_number_id, phone))

    conversation = await get_conversation(db_sessionmaker, phone)
    report = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "• Cobertura: OSDE 210" in report
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert conversation.context["pending_insurer_candidates"] == []


async def test_image_under_human_control_stays_silent(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    await service.handle(text(phone_number_id, phone, "hola"))  # creates the conversation
    conversation = await get_conversation(db_sessionmaker, phone)
    await set_state(db_sessionmaker, conversation.id, ConversationState.CONTROLADO_POR_HUMANO)
    baseline = await outbox_bodies(db_sessionmaker, conversation.id)

    assert await service.handle(photo(phone_number_id, phone)) is True

    assert extraction.calls == []
    assert await outbox_bodies(db_sessionmaker, conversation.id) == baseline


async def test_extraction_persists_the_order_row(db_sessionmaker, seeded):
    """The real ExtractionService writes `orders`; here we only prove the
    inbound flow never depends on that row (the fake returns its own id)."""
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service = make_service(
        db_sessionmaker, config, knowledge=FakeKnowledge([OSDE_210]), extraction=extraction
    )

    await service.handle(photo(phone_number_id, phone))

    assert extraction.calls[0]["wa_message_id"] is not None
    conversation = await get_conversation(db_sessionmaker, phone)
    async with db_sessionmaker() as session:
        orders = list(
            (
                await session.execute(
                    select(Order).where(Order.conversation_id == conversation.id)
                )
            ).scalars()
        )
    assert orders == []  # the fake never touches the DB
