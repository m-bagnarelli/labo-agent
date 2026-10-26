"""The pre-write gates on a read order (`complete_request`): the abbreviation
vision printed is a reading, not an operator's choice (ADR 0073). Staging,
2026-10-24: «HbA1c», read with the abbreviation «HbA1C», passed the check run
when the order was read (remembered study → A1C) and then failed the final
gates, after the patient had answered for coverage and DNI."""

import uuid
from datetime import UTC, date, datetime

from app.domain.form import FactSource, FormStatus, IntakeForm, Practice
from app.domain.order import ExtractedPractice, OrderExtraction
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.providers.knowledge import CoverageEntry
from app.services.desk import templates
from app.services.desk.engine import order_dni_note
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables
from app.services.practice_prices import ParticularPrice, prices_key

NOMEN = [
    {"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""},
    {"Abrev": "A1C", "Nombre": "HEMOGLOBINA GLICOSILADA", "Codigo": ""},
    {"Abrev": "ALG", "Nombre": "ALBUMINA GLICOSILADA", "Codigo": ""},
    {"Abrev": "MIA", "Nombre": "MICROALBUMINURIA", "Codigo": ""},
]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]
# Remembered studies (`practice_aliases`), as staging holds them.
ALIASES = {"hba1c": ("A1C",), "rac": ("MIA",)}

# What vision read on the staging order: «RAC» without an abbreviation,
# «HbA1c» with one LabWin does not use.
READ = (("Glucemia", "GLU"), ("HbA1c", "HbA1C"), ("RAC", None))


PRICES = {prices_key(["A1C"]): ParticularPrice("HEMOGLOBINA GLICOSILADA", 9000, date(2026, 3, 7))}


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(nomen=NOMEN, obrasoc=OBRASOC, medicos=[], aliases=ALIASES, prices=PRICES)


def _turn(practices: list[Practice], read=READ) -> DeskTurn:
    form = IntakeForm()
    form.status = FormStatus.COLLECTING
    form.order_id = uuid.uuid4()
    form.record("practices", [p.model_dump() for p in practices], FactSource.FROM_ORDER)
    form.record("has_order", True, FactSource.FROM_ORDER)
    form.record("sede_id", "centro")
    form.record("particular", True)
    form.record("dni", "30111222")
    extraction = OrderExtraction(
        is_medical_order=True,
        practices=[ExtractedPractice(name=n, abbreviation=a) for n, a in read],
    )
    return DeskTurn(
        tenant=TenantConfig(
            id="labdemo",
            name="LAB DEMO",
            sedes=[Sede(id="centro", name="Centro", labwin_base_url="http://localhost")],
        ),
        form=form,
        knowledge=None,
        tables=FakeTables(),
        extraction=extraction,
        patient_text="",
        now=datetime.now(UTC),
    )


def _as_read(read=READ) -> list[Practice]:
    """The form as `_read_order` leaves it: the reading, nothing chosen."""
    return [Practice(as_written=n, abbreviation=a) for n, a in read]


def _matched(turn: DeskTurn) -> dict[str, list[str]]:
    rows = turn.validated_data["practices"]
    out: dict[str, list[str]] = {}
    for row in rows:
        out.setdefault(row["as_written"], []).append(row["abbreviation"] or row["status"])
    return out


async def test_an_abbreviation_vision_printed_does_not_override_a_remembered_study():
    turn = _turn(_as_read())

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "summary_sent": True}, False)
    assert turn.terminal.kind == "summary"
    assert turn.form.status is FormStatus.READY
    assert _matched(turn) == {"Glucemia": ["GLU"], "HbA1c": ["A1C"], "RAC": ["MIA"]}
    assert not [f for f in turn.validated_data["report"] if f["level"] == "critical"]


async def test_a_remembered_study_beats_a_real_code_vision_printed():
    """Both gates follow one order (`resolve_nomen`): a remembered study
    first, then the printed abbreviation — even one LabWin does use."""
    read = (("Glucemia", "GLU"), ("HbA1c", "ALG"), ("RAC", None))
    turn = _turn(_as_read(read), read)

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "summary_sent": True}, False)
    assert _matched(turn)["HbA1c"] == ["A1C"]


async def test_a_price_asked_for_a_study_on_the_read_order_is_quoted():
    """The same mistake reached the lookups: the bot said a study printed on
    the patient's own order was not in the nomenclator."""
    turn = _turn(_as_read())

    result, is_error = await DeskTools(turn).run("lookup_price", {"practices": ["HbA1c"]})

    assert (result, is_error) == (
        {"ok": True, "priced": ["HEMOGLOBINA GLICOSILADA"], "cited": True},
        False,
    )
    assert any("9.000" in c for c in turn.citations)


async def test_an_operator_choice_still_beats_the_remembered_study():
    """ADR 0073: what an operator chose for this request's line wins, even
    over a study remembered for good."""
    practices = _as_read()
    practices[1] = Practice(
        as_written="HbA1c", abbreviation="ALG", name="ALBUMINA GLICOSILADA", code=""
    )
    turn = _turn(practices)

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "summary_sent": True}, False)
    assert _matched(turn)["HbA1c"] == ["ALG"]


async def test_a_line_vision_misread_and_nothing_resolves_still_stops_the_write():
    """Without a remembered study the reading is all there is: an abbreviation
    LabWin does not use, and a name it does not know, hand off."""
    turn = _turn(_as_read())
    turn.tables = FakeTablesWithout("hba1c")

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert result == {"ok": False, "error": "gates_failed", "handed_off": True}
    assert is_error is True
    assert turn.terminal.kind == "handoff"
    assert _matched(turn)["HbA1c"] == ["HbA1C"]


class FakeTablesWithout(FakeTables):
    def __init__(self, missing: str):
        self._missing = missing

    async def get(self, tenant_slug: str) -> GateTables:
        aliases = {k: v for k, v in ALIASES.items() if k != self._missing}
        return GateTables(nomen=NOMEN, obrasoc=OBRASOC, medicos=[], aliases=aliases)


# --- An insurer without a LabWin code (2026-10-26) ----------------------------
# The code is the ObraSoc number a LabWin write sends. A laboratory without the
# API writes nothing: reception picks the insurer by hand, so a missing code
# must not stop its preingreso. With the API it still does.


class FakeKnowledge:
    def __init__(self, entries: list[CoverageEntry]):
        self._entries = entries

    async def list_coverage(self) -> list[CoverageEntry]:
        return self._entries


def _insurer_turn(*, has_labwin_api: bool, labwin_code: str = "") -> DeskTurn:
    turn = _turn(_as_read())
    turn.form.record("particular", False)
    turn.form.record("insurer", "OSDE")
    turn.tenant = turn.tenant.model_copy(update={"has_labwin_api": has_labwin_api})
    turn.knowledge = FakeKnowledge([CoverageEntry(name="OSDE", labwin_code=labwin_code)])
    return turn


async def test_a_lab_without_the_api_prepares_an_order_whose_insurer_has_no_code():
    turn = _insurer_turn(has_labwin_api=False)

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREINGRESO_RESULT, False)
    assert turn.form.status is FormStatus.WRITING
    assert not [f for f in turn.validated_data["report"] if f["item"] == "insurer"]
    assert turn.validated_data["mutual"]["name"] == "OSDE"


async def test_a_lab_with_the_api_still_hands_off_an_insurer_without_a_code():
    turn = _insurer_turn(has_labwin_api=True)

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert result == {"ok": False, "error": "gates_failed", "handed_off": True}
    assert is_error is True
    assert turn.terminal.kind == "handoff"
    assert turn.form.status is not FormStatus.READY
    assert [f["level"] for f in turn.validated_data["report"] if f["item"] == "insurer"] == [
        "critical"
    ]


# --- No DNI without the API (2026-10-26) ---------------------------------------
# The DNI is the `HClin` a LabWin write sends. Without the API nothing is
# written and reception identifies the patient at the desk, so the request no
# longer waits for it. A DNI the order carries is still read and shown.


def _read_order_without_dni(*, dni_required: bool) -> IntakeForm:
    form = IntakeForm()
    form.require_dni(dni_required)
    form.status = FormStatus.COLLECTING
    form.record("has_order", True, FactSource.FROM_ORDER)
    form.record("practices", [], FactSource.FROM_ORDER)
    form.record("particular", True)
    form.record("sede_id", "centro")
    form.order_id = uuid.uuid4()
    return form


def test_a_lab_without_the_api_does_not_need_the_dni():
    assert "dni" not in _read_order_without_dni(dni_required=False).missing()


def test_a_lab_with_the_api_still_needs_the_dni():
    assert _read_order_without_dni(dni_required=True).missing() == ["dni"]


async def test_a_lab_without_the_api_prepares_the_order_without_a_dni():
    turn = _turn(_as_read())
    turn.tenant = turn.tenant.model_copy(update={"has_labwin_api": False})
    turn.form.dni = None
    turn.form.require_dni(False)

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREINGRESO_RESULT, False)
    assert turn.form.status is FormStatus.WRITING


async def test_a_lab_with_the_api_still_asks_for_the_dni_before_the_summary():
    turn = _turn(_as_read())
    turn.form.dni = None

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert result == {"ok": False, "error": "incomplete", "missing": ["dni"]}
    assert is_error is True


def test_the_order_read_note_never_asks_for_the_dni_without_the_api():
    assert "pedíselo" not in order_dni_note(None, required=False)
    assert "no se lo pidas" in order_dni_note(None, required=False)
    assert order_dni_note(None, required=True) == "El DNI no se pudo leer de la orden: pedíselo."
    assert order_dni_note("30111222", required=False) == "El DNI se leyó de la orden."


# --- No confirmation without the API (2026-10-26) ------------------------------
# Mariano: without the API the patient confirms nothing — at most the
# laboratory's operator checks the studies. Once the request is complete and
# the gates pass, it goes straight to the preingreso closing (the write path,
# which writes nothing for such a laboratory). With the API the patient still
# confirms the summary.

PREINGRESO_RESULT = {"ok": True, "preingreso": True}


async def test_a_lab_without_the_api_skips_the_summary_and_prepares_the_order():
    turn = _turn(_as_read())
    turn.tenant = turn.tenant.model_copy(update={"has_labwin_api": False})

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREINGRESO_RESULT, False)
    assert turn.terminal.kind == "writing"
    assert turn.terminal.message == templates.PREPARING
    assert turn.enqueue_write is True
    assert turn.form.status is FormStatus.WRITING
    assert "Confirmás" not in turn.terminal.message


async def test_a_lab_with_the_api_still_asks_the_patient_to_confirm_the_summary():
    turn = _turn(_as_read())

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "summary_sent": True}, False)
    assert turn.terminal.kind == "summary"
    assert turn.form.status is FormStatus.READY
    assert turn.enqueue_write is False
    assert templates.CONFIRM_QUESTION in turn.terminal.message


# --- A bonificación above a total (2026-10-26) ----------------------------------
# The biochemist: «cuando la suma es mayor a $150.000 … el agente debera informar
# al paciente que se le puede realizar una bonificacion, y va a derivar a humano».


def _priced_turn(bonus_from: int | None) -> DeskTurn:
    turn = _turn(_as_read())
    turn.tenant = turn.tenant.model_copy(update={"particular_bonus_from": bonus_from})
    return turn


async def test_a_total_above_the_laboratory_threshold_offers_a_bonus_and_hands_off():
    turn = _priced_turn(8_000)

    result, is_error = await DeskTools(turn).run("lookup_price", {"practices": ["HbA1c"]})

    assert (result, is_error) == (
        {"ok": True, "priced": ["HEMOGLOBINA GLICOSILADA"], "handed_off": True},
        False,
    )
    assert turn.terminal.kind == "handoff"
    assert "9.000" in turn.terminal.message
    assert templates.PARTICULAR_BONUS in turn.terminal.message


async def test_a_total_at_the_threshold_is_only_quoted():
    turn = _priced_turn(9_000)

    result, is_error = await DeskTools(turn).run("lookup_price", {"practices": ["HbA1c"]})

    assert (result, is_error) == (
        {"ok": True, "priced": ["HEMOGLOBINA GLICOSILADA"], "cited": True},
        False,
    )
    assert turn.terminal is None
    assert any("9.000" in c for c in turn.citations)


async def test_a_laboratory_without_a_threshold_never_offers_a_bonus():
    turn = _priced_turn(None)

    result, _ = await DeskTools(turn).run("lookup_price", {"practices": ["HbA1c"]})

    assert result["cited"] is True
    assert turn.terminal is None
