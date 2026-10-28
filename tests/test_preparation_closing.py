"""The closing quotes the laboratory's preparation for each study of the
order that has one (ADR 0108): verbatim, once per text, in the order's order,
last. A study without one adds nothing; a hand-off says nothing."""

from datetime import UTC, date, datetime

from app.domain.form import FormStatus, IntakeForm, Practice
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.services.desk import templates
from app.services.desk.engine import terminal_reply
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables
from app.services.practice_prices import ParticularPrice, prices_key
from app.services.study_preparation import Preparation, preparations_for

PSA = Preparation("PSA", "Concurrir al laboratorio con 8 horas de ayuno.")
URO = Preparation("Urocultivo", "- Higienizar muy bien genitales externos con agua y jabón.")
BY_PRACTICE = {"PSA": PSA, "PSL": PSA, "RDC": URO}
SEDE = Sede(id="centro", name="Centro", labwin_base_url="http://localhost")
NOMEN = [
    {"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""},
    {"Abrev": "PSA", "Nombre": "ANTIGENO PROSTATICO ESPECIFICO", "Codigo": ""},
    {"Abrev": "RDC", "Nombre": "COLONIAS RECUENTO DE", "Codigo": ""},
]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]


def test_each_text_once_in_the_orders_order():
    found = preparations_for(["GLU", "RDC", "PSA", None, "PSL", "RDC"], BY_PRACTICE)

    assert found == [URO, PSA]
    assert preparations_for(["GLU"], BY_PRACTICE) == []


def test_the_block_names_each_preparation_above_its_text():
    assert templates.preparations_text([PSA, URO]) == (
        "Indicaciones del laboratorio:\n\n"
        "*PSA*\nConcurrir al laboratorio con 8 horas de ayuno.\n\n"
        "*Urocultivo*\n- Higienizar muy bien genitales externos con agua y jabón."
    )
    assert templates.preparations_text([]) is None


def test_registered_and_preingreso_closings_end_with_them():
    block = templates.preparations_text([PSA])
    for closing in (
        templates.closing_registered(
            sede=SEDE,
            protocol_number="1",
            practices=["PSA"],
            coverage="OSDE",
            requires_authorization=True,
            insurer_notes=["Concurrir con DNI."],
            preparations=[PSA],
        ),
        templates.closing_preingreso(
            sede=SEDE,
            practices=["PSA"],
            coverage="OSDE",
            requires_authorization=True,
            insurer_notes=["Concurrir con DNI."],
            preparations=[PSA],
        ),
    ):
        assert closing.endswith(f"Concurrir con DNI.\n\n{block}")
        assert closing.count(PSA.body) == 1


def test_without_preparations_the_closing_is_as_before():
    before = templates.closing_registered(
        sede=SEDE, protocol_number="1", practices=["Glucemia"], coverage=None
    )

    assert "Indicaciones" not in before
    assert before == templates.closing_registered(
        sede=SEDE, protocol_number="1", practices=["Glucemia"], coverage=None, preparations=[]
    )


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(
            nomen=NOMEN,
            obrasoc=OBRASOC,
            medicos=[],
            prices={prices_key(["PSA"]): ParticularPrice("PSA", 9000, date(2026, 3, 7))},
            preparations=BY_PRACTICE,
        )


def _walk_in(*studies: tuple[str, str]) -> DeskTurn:
    form = IntakeForm()
    form.status = FormStatus.COLLECTING
    form.record("has_order", False)
    form.record(
        "practices",
        [Practice(as_written=w, name=w.upper(), abbreviation=a).model_dump() for w, a in studies],
    )
    form.record("sede_id", "centro")
    form.record("particular", True)
    return DeskTurn(
        tenant=TenantConfig(id="labdemo", name="LAB DEMO", sedes=[SEDE]),
        form=form,
        knowledge=None,
        tables=FakeTables(),
        extraction=None,
        patient_text="",
        now=datetime.now(UTC),
    )


async def test_a_walk_in_closing_ends_with_them_after_the_price():
    turn = _walk_in(("PSA", "PSA"), ("glucemia", "GLU"))

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "closed": "walk_in"}, False)
    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert reply.endswith(templates.preparations_text([PSA]))
    assert reply.count(PSA.body) == 1


async def test_a_walk_in_without_one_says_nothing_about_it():
    turn = _walk_in(("glucemia", "GLU"))

    await DeskTools(turn).run("complete_request", {})

    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert "Indicaciones" not in reply
