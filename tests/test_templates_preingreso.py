"""Preingreso closing (ADR 0100): the patient hears «ya tomé todos los datos»,
never «quedó registrada», and no protocol line, because nothing was written to
LabWin and reception loads it by hand."""

from app.domain.tenant import Sede
from app.services.desk import templates

PREINGRESO_HEAD = (
    "Listo, ya tomé todos los datos de tu pedido. Cuando te acerques a {sede}, "
    "en recepción lo terminan de cargar y te hacen los estudios."
)


def _sede() -> Sede:
    return Sede(
        id="central",
        name="Sede Central",
        labwin_base_url="http://mock",
        address="Av. Siempre Viva 742",
        opening_hours="Lunes a viernes de 7 a 11",
    )


def test_closing_preingreso_head_coverage_studies_sede_no_protocol():
    sede = _sede()
    text = templates.closing_preingreso(
        sede=sede,
        practices=["urocultivo"],
        coverage="OSDE",
    )

    assert PREINGRESO_HEAD.format(sede=sede.name) in text
    assert "Protocolo" not in text
    assert "registrada" not in text
    assert "Estudios: Urocultivo" in text
    assert "Cobertura: OSDE" in text
    assert f"Dirección: {sede.address}" in text
    assert "Sede:" not in text


# --- The sede's line in every closing (2026-10-26) ----------------------------
# «Sede: Sede Quilmes Oeste, Av. Calchaquí 4666, Quilmes Oeste» read oddly:
# every closing shows «Dirección:» and the address, one sede or several.


def test_the_registered_closing_shows_the_address_not_the_sede_name():
    sede = _sede()
    text = templates.closing_registered(
        sede=sede, protocol_number="990001", practices=["glucemia"], coverage="OSDE"
    )

    assert f"• Dirección: {sede.address}" in text
    assert "Sede:" not in text


def test_the_walk_in_closing_shows_the_address_not_the_sede_name():
    sede = _sede()
    text = templates.closing_walk_in(sede=sede, practices=["glucemia"], coverage="OSDE")

    assert f"• Dirección: {sede.address}" in text
    assert "Sede:" not in text


def test_a_sede_without_an_address_still_names_the_sede():
    sede = _sede().model_copy(update={"address": "  "})
    text = templates.closing_preingreso(sede=sede, practices=["glucemia"], coverage="OSDE")

    assert f"• Sede: {sede.name}" in text
    assert "Dirección" not in text


def test_the_summary_shows_the_address_not_the_sede_name():
    sede = _sede()
    text = templates.confirmation_summary(
        practices=["glucemia"], sede=sede, coverage="OSDE", dni=None
    )

    assert f"• Dirección: {sede.address}" in text
    assert "Sede:" not in text


def test_the_summary_names_a_sede_without_an_address():
    sede = _sede().model_copy(update={"address": ""})
    text = templates.confirmation_summary(
        practices=["glucemia"], sede=sede, coverage="OSDE", dni=None
    )

    assert f"• Sede: {sede.name}" in text
