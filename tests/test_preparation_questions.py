"""A patient asks how to prepare for a study (ADR 0108 amendment): when every
study asked about has the laboratory's text, code cites them verbatim; when
one has none, a person answers — never «no tengo esa información»."""

from datetime import UTC, datetime

from app.domain.form import IntakeForm
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.services.desk import templates
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables, alias_key
from app.services.study_preparation import Preparation

PSA = Preparation("PSA", "Concurrir al laboratorio con 8 horas de ayuno.")
URO = Preparation("Urocultivo", "Recolectar el chorro medio en un frasco estéril.")
NOMEN = [
    {"Abrev": "PSA", "Nombre": "ANTIGENO PROSTATICO ESPECIFICO", "Codigo": ""},
    {"Abrev": "PSL", "Nombre": "PSA LIBRE", "Codigo": ""},
    {"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""},
    {"Abrev": "RDC", "Nombre": "COLONIAS RECUENTO DE", "Codigo": ""},
    {"Abrev": "TIP", "Nombre": "TIPIFICACION DE GERMENES", "Codigo": ""},
    {"Abrev": "ATB", "Nombre": "ANTIBIOGRAMA", "Codigo": ""},
]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]
ALIASES = {alias_key("urocultivo"): ("RDC", "TIP", "ATB"), alias_key("PSA"): ("PSA",)}


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(
            nomen=NOMEN,
            obrasoc=OBRASOC,
            medicos=[],
            aliases=ALIASES,
            preparations={"PSA": PSA, "PSL": PSA, "RDC": URO},
        )


class DownTables:
    async def get(self, tenant_slug: str) -> GateTables:
        from app.services.labwin_tables import TablesUnavailable

        raise TablesUnavailable("down")


def _turn(tables=None) -> DeskTurn:
    return DeskTurn(
        tenant=TenantConfig(
            id="labdemo",
            name="LAB DEMO",
            sedes=[Sede(id="centro", name="Centro", labwin_base_url="http://localhost")],
        ),
        form=IntakeForm(),
        knowledge=None,
        tables=tables or FakeTables(),
        extraction=None,
        patient_text="",
        now=datetime.now(UTC),
    )


async def _ask(turn: DeskTurn, *studies: str) -> tuple[dict, bool]:
    return await DeskTools(turn).run("lookup_preparation", {"practices": list(studies)})


async def test_a_study_with_a_text_gets_it_cited_verbatim():
    turn = _turn()

    result, is_error = await _ask(turn, "PSA")

    assert is_error is False
    assert result["cited"] is True
    assert turn.citations == [templates.preparations_text([PSA])]
    assert turn.terminal is None


async def test_each_text_once_and_a_study_of_several_practices_counts():
    turn = _turn()

    result, _ = await _ask(turn, "PSA", "PSA libre", "urocultivo")

    assert result["cited"] is True
    assert turn.citations == [templates.preparations_text([PSA, URO])]


async def test_a_study_without_a_text_goes_to_a_person():
    turn = _turn()

    result, _ = await _ask(turn, "PSA", "glucemia")

    assert result["handed_off"] is True
    assert result["without_preparation"] == ["GLUCEMIA"]
    assert turn.terminal.kind == "handoff"
    assert turn.terminal.message == templates.HANDOFF
    assert turn.citations == []


async def test_an_unknown_study_is_asked_about_not_handed_off():
    turn = _turn()

    result, _ = await _ask(turn, "zzzz estudio raro")

    assert result["cited"] is False
    assert result["unknown"] == ["zzzz estudio raro"]
    assert turn.terminal is None
    assert turn.citations == []


async def test_no_study_named_is_an_error_for_the_model():
    result, is_error = await _ask(_turn())

    assert is_error is True
    assert result["error"] == "not_a_study"


async def test_unreadable_tables_go_to_a_person():
    turn = _turn(DownTables())

    result, _ = await _ask(turn, "PSA")

    assert result["handed_off"] is True
    assert turn.terminal.kind == "handoff"
