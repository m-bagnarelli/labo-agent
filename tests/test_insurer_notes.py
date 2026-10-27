"""What an insurer's patient hears about its charges and notice (ADR 0106).

The biochemist, for APRES: «Se le cobra el APB ($25.000) y el material
descartable ($3000).» Code says it, as written in the panel, when the bot
confirms it works with the insurer and in every closing; a particular patient
hears none of it."""

from datetime import UTC, datetime

from app.domain.form import FormStatus, IntakeForm, Practice
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.providers.knowledge import CoverageEntry, OrderCharge
from app.services.desk import templates
from app.services.desk.engine import terminal_reply
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables

APRES = CoverageEntry(
    name="APRES",
    order_charges=[
        OrderCharge(concept="APB", amount=25000),
        OrderCharge(concept="material descartable", amount=3000),
    ],
    patient_notice="Concurrir con DNI y credencial.",
)
OSDE = CoverageEntry(name="OSDE")
CHARGES = "Con APRES se cobra aparte: APB $25.000 y material descartable $3.000."
NOTICE = "Concurrir con DNI y credencial."
SEDE = Sede(id="centro", name="Centro", labwin_base_url="http://localhost")


def test_the_notes_are_the_charges_then_the_notice():
    assert templates.insurer_notes(APRES) == [CHARGES, NOTICE]
    assert templates.insurer_notes(OSDE) == []
    assert templates.insurer_notes(None) == []
    one = CoverageEntry(name="X", order_charges=[OrderCharge(concept="APB", amount=17000)])
    assert templates.insurer_notes(one) == ["Con X se cobra aparte: APB $17.000."]
    three = CoverageEntry(
        name="X",
        order_charges=[
            OrderCharge(concept="APB", amount=1000),
            OrderCharge(concept="material", amount=2000),
            OrderCharge(concept="envío", amount=3000),
        ],
    )
    assert templates.insurer_notes(three) == [
        "Con X se cobra aparte: APB $1.000, material $2.000 y envío $3.000."
    ]


def test_every_closing_says_them_after_the_authorization_note():
    notes = templates.insurer_notes(APRES)
    for closing in (
        templates.closing_preingreso(
            sede=SEDE, practices=["Glucemia"], coverage="APRES", insurer_notes=notes
        ),
        templates.closing_registered(
            sede=SEDE,
            protocol_number="1",
            practices=["Glucemia"],
            coverage="APRES",
            requires_authorization=True,
            insurer_notes=notes,
        ),
        templates.closing_walk_in(
            sede=SEDE, practices=["Glucemia"], coverage="APRES", insurer_notes=notes
        ),
    ):
        assert closing.count(CHARGES) == 1 and closing.endswith(NOTICE), closing
    registered = templates.closing_registered(
        sede=SEDE, protocol_number="1", practices=[], coverage="APRES", requires_authorization=True
    )
    assert registered.endswith("Esta cobertura requiere autorización previa.")


# --- the desk ---------------------------------------------------------------------


class FakeKnowledge:
    async def list_coverage(self) -> list[CoverageEntry]:
        return [APRES, OSDE]


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(
            nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""}], obrasoc=[], medicos=[]
        )


def _turn(form: IntakeForm | None = None) -> DeskTurn:
    return DeskTurn(
        tenant=TenantConfig(id="dralorenzatti", name="Lorenzatti", sedes=[SEDE]),
        form=form or IntakeForm(),
        knowledge=FakeKnowledge(),
        tables=FakeTables(),
        extraction=None,
        patient_text="",
        now=datetime.now(UTC),
    )


async def test_confirming_the_insurer_cites_its_charges_and_notice():
    turn = _turn()

    result, is_error = await DeskTools(turn).run(
        "lookup_coverage", {"insurer": "APRES", "practice": None}
    )

    assert is_error is False
    assert result["accepted"] is True
    assert "no los repitas" in result["notes_hint"]
    assert turn.citations == [CHARGES, NOTICE]


async def test_an_insurer_without_them_cites_nothing():
    turn = _turn()

    result, _ = await DeskTools(turn).run("lookup_coverage", {"insurer": "OSDE", "practice": None})

    assert result["accepted"] is True
    assert "notes_hint" not in result
    assert turn.citations == []


def _walk_in(*, insurer: str | None) -> DeskTurn:
    form = IntakeForm()
    form.status = FormStatus.COLLECTING
    form.record("has_order", False)
    form.record(
        "practices",
        [Practice(as_written="glucemia", name="GLUCEMIA", abbreviation="GLU").model_dump()],
    )
    form.record("sede_id", "centro")
    if insurer is None:
        form.record("particular", True)
    else:
        form.record("insurer", insurer)
    return _turn(form)


async def test_a_walk_in_closing_says_them_once():
    turn = _walk_in(insurer="APRES")
    await DeskTools(turn).run("lookup_coverage", {"insurer": "APRES", "practice": None})

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "closed": "walk_in"}, False)
    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert reply.count(CHARGES) == 1
    assert reply.count(NOTICE) == 1


async def test_a_particular_walk_in_hears_none_of_it():
    turn = _walk_in(insurer=None)

    await DeskTools(turn).run("complete_request", {})

    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert "se cobra aparte" not in reply
    assert NOTICE not in reply
