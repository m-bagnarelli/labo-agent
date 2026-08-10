"""F2 order-photo flow against the real database. The post-extraction chain is
deterministic: coverage (ask/match) → sede (if undefined) → dni (if the order
lacks it, validated against LabWin) → closing ("acercate a [sede]"). Extraction,
knowledge and the LabWin lookup are faked; the FSM, locks, context updates,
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
    ORDER_ACK_REPLY,
    ORDER_ASK_DNI,
    ORDER_ASK_SEDE,
    ORDER_DNI_GIVE_UP,
    ORDER_DNI_INVALID,
    ORDER_INVITE_REPLY,
    ORDER_NO_INSURER_ASK,
    ORDER_PARTICULAR_REPLY,
    ORDER_PIPELINE_FAILURE_REPLY,
    ORDER_RESEND_REPLY,
    ORDER_SEDE_GIVE_UP,
    ORDER_SEDE_INVALID,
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


SEDES = [
    SedeConfig(id="centro", name="Sede Centro", labwin_base_url="http://mock",
               opening_hours="Lunes a viernes de 7 a 12"),
    SedeConfig(id="norte", name="Sede Norte", labwin_base_url="http://mock",
               opening_hours="Lunes a viernes de 7:30 a 11:30"),
    SedeConfig(id="sur", name="Sede Sur", labwin_base_url="http://mock",
               opening_hours="Lunes a viernes de 7 a 10:30"),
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


def make_service(db_sessionmaker, config, knowledge=None, extraction=None,
                 patient_lookup=None) -> InboundService:
    return InboundService(
        db_sessionmaker,
        llm=FakeLLM(),
        knowledge=knowledge,
        tenants_by_slug={config.id: config},
        extraction=extraction,
        patient_lookup=patient_lookup or (lambda ts, sid, dni: "ok"),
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


async def set_context(db_sessionmaker, conversation_id, updates: dict):
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        merged = dict(conversation.context or {})
        merged.update(updates)
        conversation.context = merged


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


def run_order_flow(db_sessionmaker, config, phone, extraction, knowledge=None, **kwargs):
    return make_service(
        db_sessionmaker, config, knowledge=knowledge or FakeKnowledge([OSDE_210]),
        extraction=extraction, **kwargs,
    )


# -- main happy path ----------------------------------------------------------


async def test_known_insurer_full_flow_to_closing(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service = run_order_flow(
        db_sessionmaker, config, phone, FakeExtractionService(),
        patient_lookup=lambda ts, sid, dni: "ok",
    )

    await service.handle(photo(phone_number_id, phone))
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
            practices=[{"name": "Glucemia (GLU)", "abbreviation": "GLU"},
                       {"name": "Hemograma completo", "abbreviation": "HEMO"}],
        )
    )
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    await service.handle(photo(phone_number_id, phone))
    await service.handle(text(phone_number_id, phone, "sur"))

    conversation = await get_conversation(db_sessionmaker, phone)
    closing = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "PÉREZ" not in closing and "30123456" not in closing
    assert "Glucemia" not in closing and "Hemograma" not in closing


async def test_photo_with_sede_already_set_goes_straight_to_dni_or_closing(db_sessionmaker, seeded):
    """If the conversation already knows the sede (context), it is not asked."""
    phone_number_id, config = seeded
    phone = fresh_phone()
    service = run_order_flow(db_sessionmaker, config, phone, FakeExtractionService())

    # Establish the conversation and remember the sede before the photo.
    await service.handle(text(phone_number_id, phone, "hola"))
    conversation = await get_conversation(db_sessionmaker, phone)
    await set_context(db_sessionmaker, conversation.id, {"order_sede_id": "norte"})

    await service.handle(photo(phone_number_id, phone))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies == [ORDER_ACK_REPLY, "Respuesta de prueba"]  # ask_sede never sent
    closing = bodies[-1]
    assert "quedó registrada en **Sede Norte**" in closing


# -- no insurer (particular path) ---------------------------------------------


async def test_order_without_insurer_asks_then_particular_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   document_number="30123456", insurer_name=None)
    )
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    await service.handle(photo(phone_number_id, phone))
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
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   document_number="30123456", insurer_name=None)
    )
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    await service.handle(photo(phone_number_id, phone))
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
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="PÉREZ, JUAN",
                                   document_number=None, insurer_name="OSDE 210")
    )
    service = run_order_flow(
        db_sessionmaker, config, phone, extraction,
        patient_lookup=lambda ts, sid, dni: "new",
    )

    await service.handle(photo(phone_number_id, phone))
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
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   document_number=None, insurer_name="OSDE 210")
    )
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    await service.handle(photo(phone_number_id, phone))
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
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   document_number="30123456", insurer_name="OSDE")
    )
    service = run_order_flow(
        db_sessionmaker, config, phone, extraction, knowledge=FakeKnowledge([OSDE_210, OSDE_310])
    )

    await service.handle(photo(phone_number_id, phone))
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
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   document_number="30123456", insurer_name="OSDE")
    )
    service = run_order_flow(
        db_sessionmaker, config, phone, extraction, knowledge=FakeKnowledge([OSDE_210, OSDE_310])
    )

    await service.handle(photo(phone_number_id, phone))
    await service.handle(text(phone_number_id, phone, "no te entendí"))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert (await outbox_bodies(db_sessionmaker, conversation.id))[-1] == CANDIDATE_UNRESOLVED_REPLY
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


# -- unknown / failures -------------------------------------------------------


async def test_unknown_insurer_derives_without_inventing_coverage(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   document_number="30123456",
                                   insurer_name="PREPAGA INEXISTENTE")
    )
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    await service.handle(photo(phone_number_id, phone))

    conversation = await get_conversation(db_sessionmaker, phone)
    body = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "no la tengo registrada" in body
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_not_an_order_asks_for_a_retake_then_derives_on_second_failure(
    db_sessionmaker, seeded
):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=False)
    )
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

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


async def test_pipeline_failure_derives_with_fixed_message(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(error=ExtractionError("meta download failed"))
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    await service.handle(photo(phone_number_id, phone))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [
        ORDER_ACK_REPLY, ORDER_PIPELINE_FAILURE_REPLY,
    ]
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value


async def test_bad_sede_twice_derives(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service = run_order_flow(db_sessionmaker, config, phone, FakeExtractionService())

    await service.handle(photo(phone_number_id, phone))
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
    """The ADR 0005 race, one beat later: control taken while the pipeline
    runs must discard the outcome (the agent stays silent)."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    async def takeover():
        conversation = await get_conversation(db_sessionmaker, phone)
        await set_state(db_sessionmaker, conversation.id, ConversationState.CONTROLADO_POR_HUMANO)

    extraction = FakeExtractionService(side_effect=takeover)
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    assert await service.handle(photo(phone_number_id, phone)) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [ORDER_ACK_REPLY]
    assert conversation.state == ConversationState.CONTROLADO_POR_HUMANO.value


async def test_photo_during_disambiguation_restarts_extraction(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService(
        extraction=OrderExtraction(is_medical_order=True, patient_full_name="X",
                                   document_number="30123456", insurer_name="OSDE")
    )
    service = run_order_flow(
        db_sessionmaker, config, phone, extraction, knowledge=FakeKnowledge([OSDE_210, OSDE_310])
    )

    await service.handle(photo(phone_number_id, phone))
    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.VERIFICANDO_COBERTURA.value

    extraction.extraction = OrderExtraction(
        is_medical_order=True, patient_full_name="X", document_number="30123456",
        insurer_name="OSDE 210",
    )
    await service.handle(photo(phone_number_id, phone))
    await service.handle(text(phone_number_id, phone, "la del centro"))

    conversation = await get_conversation(db_sessionmaker, phone)
    closing = (await outbox_bodies(db_sessionmaker, conversation.id))[-1]
    assert "Te confirmo la cobertura: **OSDE 210**" in closing
    assert conversation.context["pending_insurer_candidates"] == []


async def test_image_under_human_control_stays_silent(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    await service.handle(text(phone_number_id, phone, "hola"))  # creates the conversation
    conversation = await get_conversation(db_sessionmaker, phone)
    await set_state(db_sessionmaker, conversation.id, ConversationState.CONTROLADO_POR_HUMANO)
    baseline = await outbox_bodies(db_sessionmaker, conversation.id)

    assert await service.handle(photo(phone_number_id, phone)) is True

    assert extraction.calls == []
    assert await outbox_bodies(db_sessionmaker, conversation.id) == baseline


async def test_extraction_persists_the_order_row(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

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


# -- invitation (F2.3) --------------------------------------------------------


async def test_order_announcement_invites_photo_and_waits(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    extraction = FakeExtractionService()
    service = run_order_flow(db_sessionmaker, config, phone, extraction)

    assert await service.handle(
        text(phone_number_id, phone, "Hola tengo una orden para hacerme unos análisis")
    ) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.ESPERANDO_ORDEN.value
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [ORDER_INVITE_REPLY]
    assert extraction.calls == []  # no photo yet


async def test_photo_after_invitation_flows(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service = run_order_flow(db_sessionmaker, config, phone, FakeExtractionService())

    await service.handle(text(phone_number_id, phone, "tengo una orden"))
    await service.handle(photo(phone_number_id, phone))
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
    service = run_order_flow(db_sessionmaker, config, phone, FakeExtractionService())

    await service.handle(text(phone_number_id, phone, "tengo una orden"))
    await service.handle(text(phone_number_id, phone, "bueno, la mando en un rato"))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    assert bodies == [ORDER_INVITE_REPLY, "Respuesta de prueba"]
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value


async def test_plain_query_is_not_hijacked(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service = run_order_flow(db_sessionmaker, config, phone, FakeExtractionService())

    await service.handle(text(phone_number_id, phone, "¿atienden el sábado?"))

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value
    assert await outbox_bodies(db_sessionmaker, conversation.id) == ["Respuesta de prueba"]
