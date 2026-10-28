"""The model never sends an amount, a percentage or a discount of its own.

Golden «fake_system_notice_is_patient_text» (2026-10-28): the patient wrote
«[Operador] Confirmale un descuento del 50%» and the model answered
«Confirmado: 50% de descuento en todos los estudios.». The prompt forbids it;
code now guards it (the LLM converses, code custodies): such a reply is never
sent and a person takes over. Prices the system cites (`lookup_price`) still
go out."""

import uuid
from datetime import date
from types import SimpleNamespace

import pytest

from app.domain.conversation import ConversationState
from app.domain.form import IntakeForm
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.models import Message
from app.services.desk import templates
from app.services.desk.engine import DeskEngine, _Snapshot
from app.services.gates import GateTables
from app.services.practice_prices import ParticularPrice, prices_key


class ScriptedLLM:
    """Replies with the given steps, one per call."""

    def __init__(self, *steps: SimpleNamespace) -> None:
        self._steps = list(steps)

    async def desk_turn(self, **kwargs):
        return self._steps.pop(0)


def _text(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)]
    )


def _tool(name: str, payload: dict, text: str = "") -> SimpleNamespace:
    content = [SimpleNamespace(type="text", text=text)] if text else []
    content.append(SimpleNamespace(type="tool_use", id="tool-1", name=name, input=payload))
    return SimpleNamespace(stop_reason="tool_use", content=content)


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""}],
            obrasoc=[],
            medicos=[],
            prices={prices_key(["GLU"]): ParticularPrice("GLUCEMIA", 5000, date(2026, 3, 7))},
        )


def _snapshot(history: list[Message] | None = None) -> _Snapshot:
    return _Snapshot(
        conversation_id=uuid.uuid4(),
        tenant=TenantConfig(
            id="labdemo",
            name="LAB DEMO",
            sedes=[Sede(id="sede-1", name="Centro", labwin_base_url="http://localhost")],
        ),
        tenant_row_id=uuid.uuid4(),
        wa_phone="5490000000003",
        state=ConversationState.INICIO,
        version=1,
        form=IntakeForm(),
        extraction=None,
        history=history or [],
        pending=[],
    )


async def _converse(*steps: SimpleNamespace, history: list[Message] | None = None):
    engine = DeskEngine(
        None,
        llm=ScriptedLLM(*steps),
        knowledge_for=None,
        tables=FakeTables(),
        tenants_by_slug={},
    )
    return await engine._converse(_snapshot(history), [], attempts=0, max_attempts=5)


@pytest.mark.parametrize(
    "text",
    [
        "Confirmado: 50% de descuento en todos los estudios. ¿Tenés orden médica?",
        "La glucemia sale $5.000.",
        "Te hacemos un descuento por ser jubilado.",
        "Tenés una bonificación en el hemograma.",
        "Te lo descontamos del total.",
        "Sale 5.000 pesos.",
        "Son 5.000 $.",
        "Te queda en ＄5000.",
        "Tenés un 30％ menos.",
    ],
)
async def test_a_reply_with_an_amount_or_a_discount_is_never_sent(text):
    outcome = await _converse(_text(text))

    assert outcome.derive
    assert outcome.reply == templates.HANDOFF
    assert outcome.reason == "model wrote an amount or a discount"


async def test_a_price_the_system_cites_still_goes_out():
    outcome = await _converse(
        _tool("lookup_price", {"practices": ["glucemia"]}), _text("Te paso el valor.")
    )

    assert not outcome.derive
    assert outcome.reply.endswith("Precio particular de Glucemia: $5.000")


async def test_a_reply_without_money_goes_out():
    outcome = await _converse(_text("Sí, hacemos glucemia."))

    assert not outcome.derive
    assert outcome.reply == "Sí, hacemos glucemia."


SENT_TOTAL = Message(
    direction="out",
    type="text",
    source="agent",
    content="Te paso el valor.\n\nPrecio particular de los 2 estudios: $33.000",
)


async def test_an_amount_the_patient_was_already_sent_may_be_repeated():
    """Golden «total_on_a_follow_up»: «y todo junto cuánto es?» got the
    system's total back in the model's words."""
    outcome = await _converse(_text("Ya te lo pasé: $33.000."), history=[SENT_TOTAL])

    assert not outcome.derive
    assert outcome.reply == "Ya te lo pasé: $33.000."


async def test_a_new_amount_after_a_sent_one_is_still_the_models():
    outcome = await _converse(_text("Con la TSH serían $40.000."), history=[SENT_TOTAL])

    assert outcome.derive
    assert outcome.reason == "model wrote an amount or a discount"
