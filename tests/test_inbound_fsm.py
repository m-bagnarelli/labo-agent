"""F1 critical flows against the real database: human-state silence, universal
derivation, the operator-took-control race, verbatim coverage quoting and
unsupported message types. LLM and knowledge are faked; the FSM, locks, dedupe
and outbox mechanics are real."""

import uuid

import pytest
from sqlalchemy import select

from app.domain.conversation import ConversationState
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, Message, OutboxItem
from app.providers.knowledge import CoverageEntry, KnowledgeUnavailable
from app.providers.llm import LLMError, LLMReply
from app.providers.whatsapp import InboundMessage
from app.repositories.tenants import TenantRepository
from app.services.handoff import DERIVATION_REPLY
from app.services.inbound import IMAGE_REPLY, UNSUPPORTED_REPLY, InboundService

OSDE_CONDITIONS = "*Cobertura completa*\n\n• Vitamina D con autorización\n\n*Traer DNI*"


class FakeLLM:
    def __init__(
        self, reply: LLMReply | None = None, error: Exception | None = None, side_effect=None
    ):
        self.reply = reply or LLMReply(intent="consulta_general", reply_text="Respuesta de prueba")
        self.error = error
        self.side_effect = side_effect  # async callable run before returning
        self.calls = 0

    async def converse(self, system, history, user_message, **kwargs) -> LLMReply:
        self.calls += 1
        if self.side_effect is not None:
            await self.side_effect()
        if self.error is not None:
            raise self.error
        return self.reply


class FakeKnowledge:
    def __init__(
        self, insurers=("OSDE",), coverage: CoverageEntry | None = None, unavailable: bool = False
    ):
        self.insurers = list(insurers)
        self.coverage = coverage
        self.unavailable = unavailable

    async def list_insurers(self):
        if self.unavailable:
            raise KnowledgeUnavailable("sheets down, cache expired")
        return self.insurers

    async def get_coverage(self, query):
        if self.unavailable:
            raise KnowledgeUnavailable("sheets down, cache expired")
        return self.coverage


@pytest.fixture
async def seeded(db_sessionmaker):
    phone_number_id = f"PHONE_{uuid.uuid4().hex[:8]}"
    config = TenantConfig(
        id=f"lab-{uuid.uuid4().hex[:8]}",
        name="Laboratorio de prueba",
        wa_phone_number_id=phone_number_id,
        sedes=[
            SedeConfig(
                id="centro",
                name="Sede Centro",
                labwin_base_url="http://x",
                address="Av. Test 1",
                opening_hours="7 a 12",
            )
        ],
    )
    async with db_sessionmaker() as session, session.begin():
        await TenantRepository(session).sync_from_config(config)
    return phone_number_id, config


def make_service(db_sessionmaker, config, llm=None, knowledge=None) -> InboundService:
    return InboundService(
        db_sessionmaker,
        llm=llm or FakeLLM(),
        knowledge=knowledge,
        tenants_by_slug={config.id: config},
    )


def inbound(phone_number_id, phone, text="hola", type="text", wa_message_id=None, media_id=None):
    return InboundMessage(
        wa_message_id=wa_message_id or f"wamid.{uuid.uuid4().hex}",
        from_phone=phone,
        phone_number_id=phone_number_id,
        type=type,
        text=text if type == "text" else None,
        media_id=media_id,
    )


def fresh_phone() -> str:
    return f"54911{uuid.uuid4().int % 10**8:08d}"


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


async def test_text_moves_inicio_to_consulta_general_and_replies(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service = make_service(db_sessionmaker, config)

    assert await service.handle(inbound(phone_number_id, phone)) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.CONSULTA_GENERAL.value
    assert await outbox_bodies(db_sessionmaker, conversation.id) == ["Respuesta de prueba"]


@pytest.mark.parametrize(
    "state", [ConversationState.DERIVADO_HUMANO, ConversationState.CONTROLADO_POR_HUMANO]
)
async def test_human_states_silence_but_persist(db_sessionmaker, seeded, state):
    phone_number_id, config = seeded
    phone = fresh_phone()
    llm = FakeLLM()
    service = make_service(db_sessionmaker, config, llm=llm)

    await service.handle(inbound(phone_number_id, phone))  # creates the conversation
    conversation = await get_conversation(db_sessionmaker, phone)
    await set_state(db_sessionmaker, conversation.id, state)
    baseline = await outbox_bodies(db_sessionmaker, conversation.id)

    assert await service.handle(inbound(phone_number_id, phone, text="sigo acá")) is True

    # Persisted for the panel, but not a single new outbox row and no LLM call.
    async with db_sessionmaker() as session:
        stored = (
            await session.execute(
                select(Message).where(
                    Message.conversation_id == conversation.id, Message.direction == "in"
                )
            )
        ).scalars()
        contents = [m.content for m in stored]
    assert "sigo acá" in contents
    assert await outbox_bodies(db_sessionmaker, conversation.id) == baseline
    assert llm.calls == 1  # only the first message, before the state change


@pytest.mark.parametrize(
    "llm,knowledge",
    [
        (FakeLLM(error=LLMError("api down", retryable=True)), None),
        (FakeLLM(), FakeKnowledge(unavailable=True)),
        (FakeLLM(reply=LLMReply(intent="pedir_humano", reply_text="paso a humano")), None),
    ],
    ids=["llm_error", "knowledge_unavailable", "llm_intent_pedir_humano"],
)
async def test_failures_and_handoff_intent_derive_to_human(db_sessionmaker, seeded, llm, knowledge):
    phone_number_id, config = seeded
    phone = fresh_phone()
    service = make_service(db_sessionmaker, config, llm=llm, knowledge=knowledge)

    assert await service.handle(inbound(phone_number_id, phone)) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.DERIVADO_HUMANO.value
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [DERIVATION_REPLY]


async def test_operator_takeover_during_llm_call_discards_reply(db_sessionmaker, seeded):
    """The race ADR 0005's Tx2 re-check closes: control taken mid-decision."""
    phone_number_id, config = seeded
    phone = fresh_phone()

    service_holder: dict = {}

    async def takeover():
        conversation = await get_conversation(db_sessionmaker, phone)
        await set_state(db_sessionmaker, conversation.id, ConversationState.CONTROLADO_POR_HUMANO)

    llm = FakeLLM(side_effect=takeover)
    service = make_service(db_sessionmaker, config, llm=llm)
    service_holder["s"] = service

    assert await service.handle(inbound(phone_number_id, phone)) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.CONTROLADO_POR_HUMANO.value
    assert await outbox_bodies(db_sessionmaker, conversation.id) == []  # reply discarded


async def test_coverage_conditions_quoted_verbatim(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    llm = FakeLLM(
        reply=LLMReply(
            intent="consulta_general",
            insurer_mention="osde",
            reply_text="Sí, trabajamos con OSDE. Te paso las condiciones:",
        )
    )
    knowledge = FakeKnowledge(
        coverage=CoverageEntry(name="OSDE", acronym="OSDE", conditions_text=OSDE_CONDITIONS)
    )
    service = make_service(db_sessionmaker, config, llm=llm, knowledge=knowledge)

    await service.handle(inbound(phone_number_id, phone, text="¿toman osde?"))

    conversation = await get_conversation(db_sessionmaker, phone)
    bodies = await outbox_bodies(db_sessionmaker, conversation.id)
    # Byte-for-byte: curated text is appended by code, never rewritten.
    assert bodies == [f"Sí, trabajamos con OSDE. Te paso las condiciones:\n\n{OSDE_CONDITIONS}"]


@pytest.mark.parametrize(
    "type,expected",
    [
        ("image", IMAGE_REPLY),
        ("audio", UNSUPPORTED_REPLY),
        ("sticker", UNSUPPORTED_REPLY),
        ("location", UNSUPPORTED_REPLY),
    ],
)
async def test_non_text_types_get_fixed_reply_without_state_change(
    db_sessionmaker, seeded, type, expected
):
    phone_number_id, config = seeded
    phone = fresh_phone()
    llm = FakeLLM()
    service = make_service(db_sessionmaker, config, llm=llm)

    assert await service.handle(inbound(phone_number_id, phone, type=type)) is True

    conversation = await get_conversation(db_sessionmaker, phone)
    assert conversation.state == ConversationState.INICIO.value  # untouched
    assert await outbox_bodies(db_sessionmaker, conversation.id) == [expected]
    assert llm.calls == 0


async def test_duplicate_webhook_does_not_call_llm_again(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()
    llm = FakeLLM()
    service = make_service(db_sessionmaker, config, llm=llm)
    message = inbound(phone_number_id, phone)

    assert await service.handle(message) is True
    assert await service.handle(message) is False  # Meta retry

    conversation = await get_conversation(db_sessionmaker, phone)
    assert llm.calls == 1
    assert len(await outbox_bodies(db_sessionmaker, conversation.id)) == 1


async def test_history_reaches_llm_in_order(db_sessionmaker, seeded):
    phone_number_id, config = seeded
    phone = fresh_phone()

    seen_histories: list[list[dict]] = []

    class RecordingLLM(FakeLLM):
        async def converse(self, system, history, user_message, **kwargs):
            seen_histories.append(history)
            return await super().converse(system, history, user_message, **kwargs)

    service = make_service(db_sessionmaker, config, llm=RecordingLLM())
    await service.handle(inbound(phone_number_id, phone, text="primera"))
    await service.handle(inbound(phone_number_id, phone, text="segunda"))

    assert seen_histories[0] == []  # current message excluded from history
    assert {"role": "user", "content": "primera"} in seen_histories[1]
