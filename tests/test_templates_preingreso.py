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
    assert f"Sede: {sede.name}, {sede.address}" in text
