"""Studies that are not clinical analyses (the biochemist, 2026-10-24): an
ecografía, an electrocardiogram, a Holter. The bot says the laboratory does not
do them, in code's text, instead of asking for the study's exact name — and
never reads «eco» as LabWin's ECO (esterified cholesterol)."""

import uuid
from datetime import UTC, date, datetime

from app.domain.form import FactSource, FormStatus, IntakeForm, Practice
from app.domain.order import ExtractedPractice, OrderExtraction
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.services.desk import templates
from app.services.desk.engine import terminal_reply
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables, check_practices
from app.services.practice_prices import ParticularPrice, prices_key

NOMEN = [
    {"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""},
    {"Abrev": "ECO", "Nombre": "COLESTEROL TOTAL,LIBRE ESTERIF.", "Codigo": ""},
    {"Abrev": "ECG", "Nombre": "ECHO IgG", "Codigo": ""},
    {"Abrev": "HEM", "Nombre": "HEMOGRAMA", "Codigo": ""},
]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]
PRICES = {prices_key(["GLU"]): ParticularPrice("GLUCEMIA", 5000, date(2026, 3, 7))}

NOT_ECOGRAFIA = "En el laboratorio no hacemos ecografías."


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(nomen=NOMEN, obrasoc=OBRASOC, medicos=[], prices=PRICES)


def _turn(form: IntakeForm | None = None, extraction: OrderExtraction | None = None) -> DeskTurn:
    return DeskTurn(
        tenant=TenantConfig(
            id="labdemo",
            name="LAB DEMO",
            sedes=[Sede(id="centro", name="Centro", labwin_base_url="http://localhost")],
        ),
        form=form or IntakeForm(),
        knowledge=None,
        tables=FakeTables(),
        extraction=extraction,
        patient_text="",
        now=datetime.now(UTC),
    )


async def test_asking_whether_we_do_an_ecografia_says_we_do_not():
    turn = _turn()

    result, is_error = await DeskTools(turn).run(
        "lookup_coverage", {"insurer": None, "practice": "eco abdominal"}
    )

    assert is_error is False
    assert result["not_offered"] == ["ecografías"]
    assert "practice_known" not in result
    # The model says it; code's text is kept for a closing or hand-off.
    assert turn.not_offered == [NOT_ECOGRAFIA]
    assert turn.citations == []


async def test_eco_alone_is_an_ecografia_not_labwins_eco():
    turn = _turn()

    result, _ = await DeskTools(turn).run("lookup_coverage", {"insurer": None, "practice": "eco"})

    assert result["not_offered"] == ["ecografías"]


async def test_a_study_we_do_is_still_known():
    turn = _turn()

    result, is_error = await DeskTools(turn).run(
        "lookup_coverage", {"insurer": None, "practice": "glucemia"}
    )

    assert (result, is_error) == (
        {"ok": True, "practice_known": True, "practice": "GLUCEMIA"},
        False,
    )
    assert turn.citations == []


async def test_a_price_asked_with_an_electrocardiogram_quotes_the_rest():
    turn = _turn()

    result, is_error = await DeskTools(turn).run(
        "lookup_price", {"practices": ["electrocardiograma", "glucemia"]}
    )

    assert is_error is False
    assert result["priced"] == ["GLUCEMIA"]
    assert result["not_offered"] == ["electrocardiogramas"]
    assert turn.not_offered == ["En el laboratorio no hacemos electrocardiogramas."]
    assert len(turn.citations) == 1 and "5.000" in turn.citations[0]


async def test_a_walk_in_keeps_the_studies_we_do():
    form = IntakeForm()
    form.record("has_order", False)
    turn = _turn(form)

    result, is_error = await DeskTools(turn).run(
        "record_practices", {"names": ["ecografía", "glucemia"]}
    )

    assert is_error is False
    assert result["practices"] == ["GLUCEMIA"]
    assert result["not_offered"] == ["ecografías"]
    assert [p.abbreviation for p in form.practice_list()] == ["GLU"]
    assert turn.not_offered == [NOT_ECOGRAFIA]


async def test_a_walk_in_asking_only_for_a_holter_records_nothing_and_counts_no_failure():
    form = IntakeForm()
    form.record("has_order", False)
    turn = _turn(form)

    result, is_error = await DeskTools(turn).run("record_practices", {"names": ["Holter"]})

    assert is_error is True
    assert result["error"] == "not_offered"
    assert result["not_offered"] == ["Holter"]
    assert form.practice_list() == []
    assert form.attempts == {}
    assert turn.not_offered == ["En el laboratorio no hacemos Holter."]


def _order_turn(read: list[tuple[str, str | None]]) -> DeskTurn:
    form = IntakeForm()
    form.status = FormStatus.COLLECTING
    form.order_id = uuid.uuid4()
    form.record(
        "practices",
        [Practice(as_written=n, abbreviation=a).model_dump() for n, a in read],
        FactSource.FROM_ORDER,
    )
    form.record("has_order", True, FactSource.FROM_ORDER)
    form.record("sede_id", "centro")
    form.record("particular", True)
    form.record("dni", "30111222")
    extraction = OrderExtraction(
        is_medical_order=True,
        practices=[ExtractedPractice(name=n, abbreviation=a) for n, a in read],
    )
    return _turn(form, extraction)


async def test_an_order_with_an_ecografia_loads_the_rest_and_never_lists_it():
    turn = _order_turn([("Ecografía abdominal", "ECO"), ("Glucemia", "GLU")])

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "summary_sent": True}, False)
    rows = {r["as_written"]: r for r in turn.validated_data["practices"]}
    assert rows["Ecografía abdominal"]["status"] == "not_offered"
    assert rows["Ecografía abdominal"]["abbreviation"] is None
    assert rows["Glucemia"]["abbreviation"] == "GLU"
    assert not [f for f in turn.validated_data["report"] if f["level"] == "critical"]
    assert "cografía" not in turn.terminal.message
    assert "Glucemia" in turn.terminal.message


def test_an_order_of_only_studies_we_do_not_do_has_nothing_to_load():
    checked = check_practices([ExtractedPractice(name="ECG", abbreviation="ECG")], NOMEN)

    assert checked.practices[0]["status"] == "not_offered"
    assert checked.not_offered() == ["electrocardiogramas"]
    assert checked.critical
    assert checked.unknown() == []


async def test_a_hand_off_in_the_same_turn_still_says_what_we_do_not_do():
    """The verifier, 2026-10-26: a study without a price hands off, and the
    hand-off replaced the sentence."""
    turn = _turn()

    result, _ = await DeskTools(turn).run("lookup_price", {"practices": ["eco", "hemograma"]})

    assert result["handed_off"] is True
    assert turn.terminal.kind == "handoff"
    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert reply == f"{NOT_ECOGRAFIA}\n\n{templates.HANDOFF}"


async def test_a_closing_in_the_same_turn_says_it_first_and_ends_on_its_question():
    turn = _order_turn([("Ecografía abdominal", "ECO"), ("Glucemia", "GLU")])
    turn.say_not_offered(NOT_ECOGRAFIA)

    await DeskTools(turn).run("complete_request", {})

    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)
    assert reply.startswith(NOT_ECOGRAFIA)
    assert reply.endswith(templates.CONFIRM_QUESTION)
