"""An order older than its insurer's validity goes to a person (ADR 0104).

The biochemist, 2026-10-24: «En dos casos no importa la fecha, Particulares y
OSDE. El resto si importa.» An insurer without validity days (OSDE, or one the
laboratory has not filled in yet) is never checked; neither is a particular
patient. The date is a vision reading, so a date that cannot be read, or reads
as a future one, is no finding: the patient never hears «tu orden venció» from
a misread date."""

import uuid
from datetime import UTC, date, datetime

from app.domain.form import FactSource, FormStatus, IntakeForm, Practice
from app.domain.order import ExtractedPractice, OrderExtraction
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.providers.knowledge import CoverageEntry
from app.services.desk import templates
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables
from app.services.order_date import parse_order_date

TODAY = date(2026, 10, 26)
# 12:00 in Argentina: the local date is the 26th.
NOW = datetime(2026, 10, 26, 15, 0, tzinfo=UTC)

NOMEN = [{"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": ""}]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]
PREPARED = {"ok": True, "preingreso": True}
HANDED_OFF = {"ok": False, "error": "gates_failed", "handed_off": True}


# --- reading the date ---------------------------------------------------------


def test_a_numeric_date_is_day_month_year():
    assert parse_order_date("12/10/2026", TODAY) == date(2026, 10, 12)
    assert parse_order_date("3-9-26", TODAY) == date(2026, 9, 3)
    assert parse_order_date("Fecha: 05.08.2025", TODAY) == date(2025, 8, 5)


def test_a_date_with_the_month_in_words_is_read():
    assert parse_order_date("12 de octubre de 2026", TODAY) == date(2026, 10, 12)
    assert parse_order_date("15 oct. 2026", TODAY) == date(2026, 10, 15)
    assert parse_order_date("1° de Septiembre del 2026", TODAY) == date(2026, 9, 1)
    assert parse_order_date("26 octubre 2026", TODAY) == date(2026, 10, 26)
    assert parse_order_date("1º de octubre de 2026", TODAY) == date(2026, 10, 1)


def test_what_is_not_a_full_past_date_is_not_read():
    assert parse_order_date(None, TODAY) is None
    assert parse_order_date("", TODAY) is None
    assert parse_order_date("octubre", TODAY) is None
    assert parse_order_date("12/10", TODAY) is None
    assert parse_order_date("31/02/2026", TODAY) is None
    # Tomorrow: a misread, not an order from the future.
    assert parse_order_date("27/10/2026", TODAY) is None


def test_two_different_dates_are_not_a_reading():
    assert parse_order_date("12/10/2026 - 01/09/2026", TODAY) is None
    assert parse_order_date("12/10/2026 (12/10/26)", TODAY) == date(2026, 10, 12)


# --- the check at the pre-write gates -----------------------------------------


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(nomen=NOMEN, obrasoc=OBRASOC, medicos=[])


class FakeKnowledge:
    def __init__(self, entries: list[CoverageEntry]):
        self._entries = entries

    async def list_coverage(self) -> list[CoverageEntry]:
        return self._entries


COVERAGE = [
    CoverageEntry(name="MEDIFE", order_validity_days=60),
    CoverageEntry(name="OSDE"),
]


def _turn(order_date: str | None, *, insurer: str | None = "MEDIFE") -> DeskTurn:
    form = IntakeForm()
    form.require_dni(False)
    form.status = FormStatus.COLLECTING
    form.order_id = uuid.uuid4()
    form.record(
        "practices",
        [Practice(as_written="Glucemia", abbreviation="GLU").model_dump()],
        FactSource.FROM_ORDER,
    )
    form.record("has_order", True, FactSource.FROM_ORDER)
    form.record("sede_id", "centro")
    if insurer is None:
        form.record("particular", True)
    else:
        form.record("particular", False)
        form.record("insurer", insurer)
    extraction = OrderExtraction(
        is_medical_order=True,
        practices=[ExtractedPractice(name="Glucemia", abbreviation="GLU")],
        order_date=order_date,
    )
    return DeskTurn(
        tenant=TenantConfig(
            id="dralorenzatti",
            name="Lorenzatti",
            sedes=[Sede(id="centro", name="Centro", labwin_base_url="http://localhost")],
            has_labwin_api=False,
        ),
        form=form,
        knowledge=FakeKnowledge(COVERAGE),
        tables=FakeTables(),
        extraction=extraction,
        patient_text="",
        now=NOW,
    )


async def test_an_order_past_its_insurers_days_goes_to_a_person():
    turn = _turn("26/08/2026")

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (HANDED_OFF, True)
    assert turn.terminal.kind == "handoff"
    assert turn.terminal.message == templates.HANDOFF
    assert "venc" not in turn.terminal.message
    assert turn.form.status is not FormStatus.WRITING
    assert [f for f in turn.validated_data["report"] if f["item"] == "order_date"] == [
        {
            "item": "order_date",
            "level": "critical",
            "detail": "order dated 2026-08-26 is past MEDIFE's 60 days",
        }
    ]
    assert turn.validated_data["order_date"] == {
        "as_written": "26/08/2026",
        "date": "2026-08-26",
        "valid_days": 60,
        "status": "expired",
    }


async def test_an_order_on_its_last_day_goes_on():
    turn = _turn("27/08/2026")

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREPARED, False)
    assert turn.validated_data["order_date"]["status"] == "valid"
    assert not [f for f in turn.validated_data["report"] if f["item"] == "order_date"]


async def test_an_insurer_without_days_never_checks_the_date():
    turn = _turn("10/03/2024", insurer="OSDE")

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREPARED, False)
    assert turn.validated_data["order_date"]["status"] == "not_checked"


async def test_a_particular_patient_never_checks_the_date():
    turn = _turn("10/03/2024", insurer=None)

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREPARED, False)
    assert turn.validated_data["order_date"]["status"] == "not_checked"


async def test_a_date_that_cannot_be_read_goes_on():
    turn = _turn("1O/O8/2O26")

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREPARED, False)
    assert turn.validated_data["order_date"]["status"] == "unread"


async def test_an_order_without_a_date_goes_on_as_before():
    turn = _turn(None)

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == (PREPARED, False)
    assert turn.validated_data["order_date"]["status"] == "unread"
