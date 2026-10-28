"""A laboratory with one sede names its address, not the sede (Mariano, 2026-10-28).

dralorenzatti has one sede, so «Sede Quilmes Oeste: Lunes a Viernes de 8:00 am a
11:00 am» named a sede the patient never chose. It now reads «Dirección: …» and
«Horario: …», and the closing says «Acercate al laboratorio». Laboratories with
several sedes keep the sede's name. Weekdays are lowercase except the first word
of the line (RAE), in every laboratory."""

from datetime import UTC, datetime

from app.domain.form import FormStatus, IntakeForm, Practice
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.prompts.desk import build_desk_system
from app.services.desk import templates
from app.services.desk.engine import terminal_reply
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables
from app.services.opening_hours import present_opening_hours

NOMEN = [{"Abrev": "FVD", "Nombre": "FLUJO VAGINAL", "Codigo": ""}]
OBRASOC = [{"Numero": "1", "Nombre": "PARTICULAR"}]
# FLUJO VAGINAL: Monday to Friday, results in 4 working days.
TIMING = {"FVD": ((0, 1, 2, 3, 4), 4)}

QUILMES = Sede(
    id="quilmes-oeste",
    name="Sede Quilmes Oeste",
    labwin_base_url="http://localhost",
    address="Av. Calchaquí 4666, Quilmes Oeste",
    opening_hours="Lunes a sábados de 8:00 a 11:00",
)
CENTRO = Sede(
    id="centro",
    name="Sede Centro",
    labwin_base_url="http://localhost",
    address="Av. Ejemplo 1234, Centro",
    opening_hours="Lunes a sábados de 8:00 a 11:00",
)
NORTE = Sede(
    id="norte",
    name="Sede Norte",
    labwin_base_url="http://localhost",
    address="Calle Ficticia 567, Barrio Norte",
    opening_hours="Lunes a sábados de 8:00 a 11:00",
)

FLUJO_DAYS = "Lunes a viernes de 8:00 am a 11:00 am"
RESULTS = "Los resultados de Flujo vaginal están en 4 días hábiles."


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(nomen=NOMEN, obrasoc=OBRASOC, medicos=[], timing=TIMING)


def _turn(*sedes: Sede, walk_in: bool = False) -> DeskTurn:
    form = IntakeForm()
    if walk_in:
        form.status = FormStatus.COLLECTING
        form.record("has_order", False)
        form.record(
            "practices",
            [
                Practice(
                    as_written="flujo vaginal", name="FLUJO VAGINAL", abbreviation="FVD"
                ).model_dump()
            ],
        )
        form.record("sede_id", sedes[0].id)
        form.record("particular", True)
    return DeskTurn(
        tenant=TenantConfig(id="lab", name="Lab", sedes=list(sedes)),
        form=form,
        knowledge=None,
        tables=FakeTables(),
        extraction=None,
        patient_text="",
        now=datetime.now(UTC),
    )


async def _hours(turn: DeskTurn, weekday: str | None, practices: list[str] | None) -> None:
    result, is_error = await DeskTools(turn).run(
        "opening_hours", {"sede": None, "weekday": weekday, "practices": practices}
    )
    assert is_error is False, result


async def test_one_sede_names_the_address_and_the_studys_hours():
    """The staging message of 2026-10-28, reproduced."""
    turn = _turn(QUILMES)

    await _hours(turn, "jueves", ["flujo vaginal"])

    assert turn.citations == [
        f"Dirección: Av. Calchaquí 4666, Quilmes Oeste\nHorario: {FLUJO_DAYS}",
        RESULTS,
    ]


async def test_one_sede_without_studies_names_the_address_and_its_hours():
    turn = _turn(QUILMES)

    await _hours(turn, "jueves", None)

    assert turn.citations == [
        "Dirección: Av. Calchaquí 4666, Quilmes Oeste\nHorario: Lunes a sábados de 8:00 am a 11:00 am"
    ]


async def test_one_sede_without_a_day_shows_the_address_and_hours():
    turn = _turn(QUILMES)

    await _hours(turn, None, None)

    assert turn.citations == [
        "Dirección: Av. Calchaquí 4666, Quilmes Oeste\nHorario: Lunes a sábados de 8:00 am a 11:00 am"
    ]


async def test_several_sedes_keep_each_sedes_name():
    turn = _turn(CENTRO, NORTE)

    await _hours(turn, "jueves", ["flujo vaginal"])

    assert turn.citations == [
        f"Sede Centro: {FLUJO_DAYS}",
        f"Sede Norte: {FLUJO_DAYS}",
        RESULTS,
    ]


async def test_several_sedes_without_a_day_keep_the_sede_card():
    turn = _turn(CENTRO, NORTE)

    await _hours(turn, None, None)

    assert turn.citations[0] == (
        "Sede Centro\nAv. Ejemplo 1234, Centro\nLunes a sábados de 8:00 am a 11:00 am"
    )


async def test_one_sede_walk_in_closing_goes_to_the_laboratory_and_says_the_hours_once():
    turn = _turn(QUILMES, walk_in=True)
    await _hours(turn, "jueves", ["flujo vaginal"])

    result, _ = await DeskTools(turn).run("complete_request", {})
    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)

    assert result == {"ok": True, "closed": "walk_in"}
    assert reply.startswith("Acercate al laboratorio para hacerte el estudio.")
    assert "Sede Quilmes Oeste" not in reply
    assert reply.count(FLUJO_DAYS) == 1


async def test_several_sedes_walk_in_closing_names_the_sede():
    turn = _turn(CENTRO, NORTE, walk_in=True)

    await DeskTools(turn).run("complete_request", {})
    reply = terminal_reply(turn.terminal, turn.citations, turn.not_offered)

    assert reply.startswith("Acercate a Sede Centro para hacerte el estudio.")


def test_weekdays_are_lowercase_but_the_first_word():
    shown = present_opening_hours("Lunes a Viernes de 7:00 a 11:00, Sábados de 8:00 a 10:00")

    assert shown == "Lunes a viernes de 7:00 am a 11:00 am, sábados de 8:00 am a 10:00 am"
    assert present_opening_hours(shown) == shown
    assert present_opening_hours("lunes a viernes de 7:00 a 11:00").startswith("Lunes a viernes")


def test_one_sede_preingreso_closing_goes_to_the_laboratory():
    one = templates.closing_preingreso(
        sede=QUILMES, practices=["Hemograma"], coverage="OSDE", only_sede=True
    )
    several = templates.closing_preingreso(sede=CENTRO, practices=["Hemograma"], coverage="OSDE")

    assert "Cuando te acerques al laboratorio, en recepción" in one
    assert "Sede Quilmes Oeste" not in one
    assert "Cuando te acerques a Sede Centro, en recepción" in several


def test_the_prompt_of_one_sede_sends_the_patient_to_the_laboratory():
    one = build_desk_system(TenantConfig(id="lab", name="Lab", sedes=[QUILMES]))
    several = build_desk_system(TenantConfig(id="lab", name="Lab", sedes=[CENTRO, NORTE]))

    assert "«No hace falta turno: te acercás al laboratorio en el horario de atención.»" in one
    assert "a la sede en el horario" not in one
    assert "«No hace falta turno: te acercás a la sede en el horario de atención.»" in several
