"""«¿Atienden hoy?» answers today's hours even when the model passes no day.

Golden «hours_today» (2026-10-28): the model called `opening_hours` without
`weekday`, so every sede card went out, Sede Norte's Saturday included. When
the model passes no day, code takes it from the patient's message: a weekday
they named, «hoy» or «mañana» (Argentina's clock). «a la mañana» is a time
of day, not tomorrow."""

from datetime import UTC, datetime

import pytest

from app.domain.form import IntakeForm
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.services.desk.tools import DeskTools, DeskTurn
from app.services.gates import GateTables

CENTRO = Sede(
    id="centro",
    name="Sede Centro",
    labwin_base_url="http://localhost",
    address="Av. Ejemplo 1234, Centro",
    opening_hours="Lunes a viernes de 7:00 a 12:00",
)
NORTE = Sede(
    id="norte",
    name="Sede Norte",
    labwin_base_url="http://localhost",
    address="Calle Ficticia 567, Barrio Norte",
    opening_hours="Lunes a viernes de 7:30 a 11:30, sábados de 8:00 a 11:00",
)
# Wednesday 2026-10-28, 10:00 in Argentina (13:00 UTC).
WEDNESDAY = datetime(2026, 10, 28, 13, 0, tzinfo=UTC)
# Friday 2026-10-30, 23:30 in Argentina: already Saturday 02:30 in UTC.
FRIDAY_NIGHT = datetime(2026, 10, 31, 2, 30, tzinfo=UTC)

WEEKDAY_LINES = [
    "Sede Centro: Lunes a viernes de 7:00 am a 12:00 pm",
    "Sede Norte: Lunes a viernes de 7:30 am a 11:30 am",
]
SATURDAY_LINES = ["Sede Norte: Sábados de 8:00 am a 11:00 am"]


class FakeTables:
    async def get(self, tenant_slug: str) -> GateTables:
        return GateTables(nomen=[], obrasoc=[], medicos=[])


async def _cited(patient_text: str, *, weekday: str | None = None, now=WEDNESDAY) -> list[str]:
    turn = DeskTurn(
        tenant=TenantConfig(id="lab", name="Lab", sedes=[CENTRO, NORTE]),
        form=IntakeForm(),
        knowledge=None,
        tables=FakeTables(),
        extraction=None,
        patient_text=patient_text,
        now=now,
    )
    result, is_error = await DeskTools(turn).run(
        "opening_hours", {"sede": None, "weekday": weekday, "practices": None}
    )
    assert is_error is False, result
    return turn.citations


@pytest.mark.parametrize(
    ("text", "now", "lines"),
    [
        ("hola, ¿atienden hoy?", WEDNESDAY, WEEKDAY_LINES),
        ("¿y mañana abren?", FRIDAY_NIGHT, SATURDAY_LINES),
        ("¿atienden el sábado?", WEDNESDAY, SATURDAY_LINES),
    ],
)
async def test_the_day_comes_from_the_message_when_the_model_passes_none(text, now, lines):
    assert await _cited(text, now=now) == lines


@pytest.mark.parametrize("text", ["¿atienden a la mañana?", "¿abren de mañana?"])
async def test_the_morning_is_not_tomorrow(text):
    cited = await _cited(text)

    assert cited[0].startswith("Sede Centro\nAv. Ejemplo 1234")


async def test_without_a_day_every_sede_card_goes_out_as_before():
    cited = await _cited("¿qué horario tienen?")

    assert len(cited) == 2
    assert "sábados" in cited[1]


async def test_the_models_day_wins():
    assert await _cited("¿atienden hoy?", weekday="sábado") == SATURDAY_LINES


@pytest.mark.parametrize(
    "text",
    [
        "hoy me hice unos estudios en otro lado, ¿qué horario tienen?",
        "el lunes me hice estudios, ¿qué horario tienen?",
    ],
)
async def test_a_day_outside_the_question_does_not_narrow(text):
    """The review of #244: only the asked part («¿…») names the day."""
    cited = await _cited(text)

    assert len(cited) == 2
    assert cited[0].startswith("Sede Centro\nAv. Ejemplo 1234")


async def test_without_a_question_mark_the_whole_message_still_names_the_day():
    assert await _cited("hola, atienden hoy, gracias") == WEEKDAY_LINES
