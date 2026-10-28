"""A particular walk-in hears its price at the closing (Mariano, 2026-10-26).

A patient without an order who goes particular used to leave without knowing
what it costs, unless they asked: «Particular» → «Acercate a …», no amount.
The closing now carries the laboratory's particular total, code's text, when
every study has a price; when one has none it closes as before, without a
hand-off, because the patient did not ask (ADR 0096 amendment)."""

from datetime import UTC, date, datetime

from app.domain.form import FormStatus, IntakeForm, Practice
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.services.desk import templates
from app.services.desk.engine import terminal_reply
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables
from app.services.practice_prices import ParticularPrice, prices_key

NOMEN = [
    {"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""},
    {"Abrev": "HEM", "Nombre": "HEMOGRAMA", "Codigo": ""},
    {"Abrev": "TSH", "Nombre": "TIROTROFINA", "Codigo": ""},
]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]
PRICES = {
    prices_key(["GLU"]): ParticularPrice("GLUCEMIA", 5000, date(2026, 3, 7)),
    prices_key(["TSH"]): ParticularPrice("TSH", 16500, date(2026, 3, 7)),
}
GLUCEMIA_PRICE = "Precio particular de Glucemia: $5.000"


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(nomen=NOMEN, obrasoc=OBRASOC, medicos=[], prices=PRICES)


def _walk_in(
    *studies: tuple[str, str], particular: bool = True, bonus_from: int | None = None
) -> DeskTurn:
    form = IntakeForm()
    form.status = FormStatus.COLLECTING
    form.record("has_order", False)
    form.record(
        "practices",
        [Practice(as_written=w, name=w.upper(), abbreviation=a).model_dump() for w, a in studies],
    )
    form.record("sede_id", "centro")
    if particular:
        form.record("particular", True)
    else:
        form.record("insurer", "OSDE")
    return DeskTurn(
        tenant=TenantConfig(
            id="labdemo",
            name="LAB DEMO",
            sedes=[Sede(id="centro", name="Centro", labwin_base_url="http://localhost")],
            particular_bonus_from=bonus_from,
        ),
        form=form,
        knowledge=None,
        tables=FakeTables(),
        extraction=None,
        patient_text="",
        now=datetime.now(UTC),
    )


async def _close(turn: DeskTurn) -> str:
    result, is_error = await DeskTools(turn).run("complete_request", {})
    assert (result, is_error) == ({"ok": True, "closed": "walk_in"}, False)
    return terminal_reply(turn.terminal, turn.citations, turn.not_offered)


async def test_a_particular_walk_in_hears_the_price_at_the_closing():
    reply = await _close(_walk_in(("glucemia", "GLU")))

    assert reply.startswith("Acercate al laboratorio")
    assert reply.endswith(GLUCEMIA_PRICE)


async def test_several_priced_studies_get_one_total():
    reply = await _close(_walk_in(("glucemia", "GLU"), ("tsh", "TSH")))

    assert reply.endswith("Precio particular de los 2 estudios: $21.500")
    assert "$5.000" not in reply


async def test_a_study_without_a_price_closes_without_amount_and_without_hand_off():
    turn = _walk_in(("glucemia", "GLU"), ("hemograma", "HEM"))

    reply = await _close(turn)

    assert turn.terminal.kind == "closing_walk_in"
    assert "$" not in reply
    assert "Precio" not in reply


async def test_a_walk_in_with_an_insurer_hears_no_price():
    reply = await _close(_walk_in(("glucemia", "GLU"), particular=False))

    assert "$" not in reply


async def test_a_price_asked_in_the_same_turn_is_said_once():
    turn = _walk_in(("glucemia", "GLU"))
    await DeskTools(turn).run("lookup_price", {"practices": ["glucemia"]})

    reply = await _close(turn)

    assert reply.count(GLUCEMIA_PRICE) == 1
    assert reply.endswith(GLUCEMIA_PRICE)


async def test_a_total_above_the_bonus_threshold_hands_off_like_a_question():
    turn = _walk_in(("glucemia", "GLU"), ("tsh", "TSH"), bonus_from=20000)

    result, _ = await DeskTools(turn).run("complete_request", {})

    assert result == {"ok": True, "handed_off": True}
    assert turn.terminal.kind == "handoff"
    assert turn.terminal.message.startswith("Precio particular de los 2 estudios: $21.500")
    assert templates.PARTICULAR_BONUS in turn.terminal.message
    assert turn.form.status is not FormStatus.DONE


# --- One study is «el estudio» (2026-10-26) -----------------------------------


def _sede() -> Sede:
    return Sede(id="centro", name="Centro", labwin_base_url="http://localhost")


def test_the_walk_in_closing_speaks_of_one_study_in_the_singular():
    one = templates.closing_walk_in(sede=_sede(), practices=["Orina completa"], coverage=None)
    two = templates.closing_walk_in(sede=_sede(), practices=["Glucemia", "TSH"], coverage=None)

    assert one.startswith("Acercate a Centro para hacerte el estudio.")
    assert two.startswith("Acercate a Centro para hacerte los estudios.")


def test_the_preingreso_closing_speaks_of_one_study_in_the_singular():
    one = templates.closing_preingreso(sede=_sede(), practices=["Orina completa"], coverage=None)
    two = templates.closing_preingreso(sede=_sede(), practices=["Glucemia", "TSH"], coverage=None)

    assert "te hacen el estudio." in one
    assert "te hacen los estudios." in two
