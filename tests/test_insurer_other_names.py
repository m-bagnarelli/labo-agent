"""Other names for an insurer, in «Sigla» separated by commas (ADR 0105).

The biochemist, 2026-10-24: «Emeca, Ayuda Médica, UCMQ y Unidad Coronaria es
la misma empresa con distinto nombre, es decir, son sinonimos. [...] muchas
veces la orden dice UCMQ u Unidad Coronaria pero el paciente tiene Metodo, por
lo que siempre deberiamos consultarle al paciente si tiene o no Metodo.»

Each name in «Sigla» identifies its row the way one acronym did. Two rows that
share them (with and without Método) are a list the patient picks from, in
the chat and when an order photo names one of them."""

import uuid
from types import SimpleNamespace

from app.domain.conversation import ConversationState
from app.domain.form import IntakeForm
from app.domain.order import ExtractedPractice, OrderExtraction
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.providers.knowledge import CoverageEntry
from app.services.coverage import chat_insurer, match_insurer
from app.services.coverage_admin import findings
from app.services.desk import choices
from app.services.desk.engine import DeskEngine, _Snapshot

NAMES = "UNIDAD CORONARIA, UCMQ, EMECA, AYUDA MÉDICA"
# «MÉTODO» first: the list shows it as the row's title, and a patient who
# says «Método» names this row alone.
METODO = CoverageEntry(name="UNIDAD CORONARIA (MÉTODO)", acronym=f"MÉTODO, {NAMES}")
SIN_METODO = CoverageEntry(name="UNIDAD CORONARIA (SIN MÉTODO)", acronym=NAMES)
OSDE = CoverageEntry(name="OSDE")
SWISS = CoverageEntry(name="SWISS MEDICAL", acronym="SMG")


def test_sigla_holds_several_names_separated_by_commas():
    assert SIN_METODO.acronyms == ["UNIDAD CORONARIA", "UCMQ", "EMECA", "AYUDA MÉDICA"]
    assert METODO.acronyms[0] == "MÉTODO"
    assert SWISS.acronyms == ["SMG"]
    assert OSDE.acronyms == []
    assert CoverageEntry(name="X", acronym=" A ;B,, ").acronyms == ["A", "B"]


def test_each_other_name_identifies_its_row():
    entries = [OSDE, METODO]

    for written in ("UCMQ", "Emeca", "ayuda medica", "Unidad Coronaria"):
        assert match_insurer(entries, written).entry == METODO, written
        assert chat_insurer(entries, written).kind == "settled", written


def test_rows_sharing_the_names_are_a_list_to_pick_from():
    entries = [OSDE, METODO, SIN_METODO]

    for written in ("UCMQ", "Emeca", "Unidad Coronaria"):
        verdict = chat_insurer(entries, written)
        assert verdict.kind == "list", written
        assert [e.name for e in verdict.entries] == [METODO.name, SIN_METODO.name], written
    assert [e.name for e in match_insurer(entries, "UCMQ 210").candidates] == [
        METODO.name,
        SIN_METODO.name,
    ]
    assert chat_insurer(entries, "Método").entries == (METODO,)


def test_a_single_acronym_works_as_before():
    entries = [OSDE, SWISS]

    assert chat_insurer(entries, "SMG").entries == (SWISS,)
    assert match_insurer(entries, "SMG 20").entry == SWISS
    assert match_insurer(entries, "OSDE").entry == OSDE
    assert chat_insurer(entries, "IOMA").kind == "none"


def test_the_list_titles_tell_the_two_rows_apart():
    offered = choices.insurers([METODO, SIN_METODO])

    assert [o.title for o in offered.options] == ["MÉTODO", "UNIDAD CORONARIA", "Ninguna de estas"]
    assert [o.description for o in offered.options[:2]] == [METODO.name, SIN_METODO.name]
    assert [o.reply for o in offered.options[:2]] == [METODO.name, SIN_METODO.name]
    assert choices.insurers([SWISS]).options[0].title == "SMG"


def test_the_panel_warns_about_each_new_name_another_row_already_has():
    before = [OSDE]
    after = [OSDE, CoverageEntry(name="OSDE BINARIO", acronym="OB, OSDE")]

    shared = [f for f in findings(before, after, None) if f.code == "shared_acronym"]

    assert [f.message.split(":")[0] for f in shared] == [
        "La sigla «OSDE» también identifica a OSDE"
    ]


# --- an order photo that names one of them -----------------------------------


class FakeKnowledge:
    def __init__(self, entries: list[CoverageEntry]):
        self._entries = entries

    async def list_coverage(self) -> list[CoverageEntry]:
        return self._entries


def _snapshot(insurer: str) -> _Snapshot:
    extraction = OrderExtraction(
        is_medical_order=True,
        insurer_name=insurer,
        practices=[ExtractedPractice(name="Glucemia", abbreviation="GLU")],
    )
    return _Snapshot(
        conversation_id=uuid.uuid4(),
        tenant=TenantConfig(
            id="dralorenzatti",
            name="Lorenzatti",
            sedes=[Sede(id="centro", name="Centro", labwin_base_url="http://localhost")],
            has_labwin_api=False,
        ),
        tenant_row_id=uuid.uuid4(),
        wa_phone="5490000000003",
        state=ConversationState.INICIO,
        version=1,
        form=IntakeForm(),
        extraction=None,
        history=[],
        pending=[],
        photo_order=SimpleNamespace(id=uuid.uuid4(), extraction=extraction.model_dump()),
    )


def _engine(entries: list[CoverageEntry]) -> DeskEngine:
    return DeskEngine(
        None,
        llm=None,
        knowledge_for=lambda slug: FakeKnowledge(entries),
        tables=None,
        tenants_by_slug={},
    )


async def test_an_order_naming_a_shared_name_asks_which_one():
    snap = _snapshot("UCMQ")

    outcome, notes = await _engine([OSDE, METODO, SIN_METODO])._read_order(snap)

    assert outcome is None
    assert snap.form.value("insurer") is None
    note = notes[0]
    assert "«UCMQ»" in note
    assert METODO.name in note and SIN_METODO.name in note
    assert "record_field" in note
    assert "no figura" not in note


async def test_an_order_naming_one_row_still_records_it():
    snap = _snapshot("Emeca")

    _, notes = await _engine([OSDE, METODO])._read_order(snap)

    assert snap.form.value("insurer") == METODO.name
    assert f"La orden trae la obra social {METODO.name}: no se la pidas." in notes[0]


async def test_an_order_naming_an_unknown_insurer_is_asked_as_before():
    snap = _snapshot("IOMA")

    _, notes = await _engine([OSDE, METODO])._read_order(snap)

    assert snap.form.value("insurer") is None
    assert "que no figura entre las coberturas" in notes[0]
