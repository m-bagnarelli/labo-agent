"""The LabWin InterChg TXT the lab imports (ADR 0109).

Pure domain, no database. The golden file holds fictitious orders only: an
invented patient, a fake DNI. The real export (`local/labwin_sample.txt`) has
patient data, so it lives outside git and its test skips when it is absent.
"""

from datetime import date, datetime
from pathlib import Path

import pytest

from app.domain.labwin_txt import (
    DETERMINACIONES_COLUMNS,
    PACIENTES_COLUMNS,
    ExportHeader,
    ExportOrder,
    ExportPractice,
    held_reasons,
    parse,
    render,
    serialize,
)

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "fixtures" / "labwin_interchg_golden.txt"
SAMPLE = ROOT / "local" / "labwin_sample.txt"

HEADER = ExportHeader(
    lab_lines=("LABORATORIO DE PRUEBA", "Av. Siempreviva 742"),
    since=datetime(2026, 12, 14, 0, 0),
    until=datetime(2026, 12, 15, 23, 59),
    kind="P",
    s="5",
)


def _order(**overrides) -> ExportOrder:
    values = dict(
        numero=1001,
        sucursal=0,
        created_at=datetime(2026, 12, 14, 9, 5),
        hclin="11222333",
        full_name="Muñoz, José Ángel",
        surname="Muñoz",
        given_names="José Ángel",
        sex="0",
        birth_date=date(1980, 5, 17),
        mutual="52",
        credential="0012345/01",
        phone="5491100000000",
        doctor="Pérez, Ana",
        prescribed_on=date(2026, 12, 10),
        home_visit=False,
        external_id="7f1c2a9e-0000-4000-8000-000000000001",
        practices=(ExportPractice("hemograma", "HEM"), ExportPractice("glucemia", "GLU")),
        comment=None,
    )
    values.update(overrides)
    return ExportOrder(**values)


def _golden_orders() -> list[ExportOrder]:
    return [
        _order(),
        _order(
            numero=1002,
            hclin="99888777",
            full_name="Gómez Peña, María",
            surname="Gómez Peña",
            given_names="María",
            mutual="1",
            doctor="",
            prescribed_on=None,
            home_visit=True,
            external_id="7f1c2a9e-0000-4000-8000-000000000002",
            practices=(ExportPractice("TSH", "TSH"),),
            comment="Pidió turno a domicilio\nTimbre 2°B; portón negro",
        ),
        _order(
            numero=29,
            sucursal=90,
            hclin="30111222",
            full_name="Núñez Ibáñez Begoña",
            surname="",
            given_names="",
            mutual="80",
            external_id="7f1c2a9e-0000-4000-8000-000000000003",
            practices=(ExportPractice("urocultivo", "URO"),),
        ),
    ]


def _lines(data: bytes) -> list[str]:
    return data.decode("latin-1").split("\r\n")


def test_matches_the_golden_file() -> None:
    assert render(HEADER, _golden_orders()) == GOLDEN.read_bytes()


def test_column_headers_have_76_and_20_names() -> None:
    assert len(PACIENTES_COLUMNS) == 76
    assert len(DETERMINACIONES_COLUMNS) == 20
    lines = _lines(render(HEADER, _golden_orders()))
    assert lines[lines.index("[Pacientes]") + 1] == ";".join(PACIENTES_COLUMNS)
    assert lines[lines.index("[Determinaciones]") + 1] == ";".join(DETERMINACIONES_COLUMNS)


def test_header_comments_and_sections() -> None:
    lines = _lines(render(HEADER, _golden_orders()))
    assert lines[:8] == [
        "; LabWin 3.65 - InterChg",
        ";M LABORATORIO DE PRUEBA",
        ";M Av. Siempreviva 742",
        ";D 14-12-2026|00:00",
        ";H 15-12-2026|23:59",
        ";T P",
        ";S 5",
        "[Pacientes]",
    ]
    assert "[Data]" in lines


def test_every_record_keeps_its_field_count() -> None:
    lines = _lines(render(HEADER, _golden_orders()))
    records = [line for line in lines if line[:2] in ("P ", "D ")]
    assert [line[0] for line in records] == ["P", "D", "D", "P", "D", "P", "D"]
    for line in records:
        expected = 76 if line[0] == "P" else 20
        assert len(line[2:].split(";")) == expected


def test_crlf_only_and_ends_with_crlf() -> None:
    data = render(HEADER, _golden_orders())
    assert data.endswith(b"\r\n")
    assert data.count(b"\n") == data.count(b"\r\n")
    assert b"\r" not in data.replace(b"\r\n", b"")


def test_latin1_keeps_enie_and_accents() -> None:
    data = render(HEADER, _golden_orders())
    assert "MUÑOZ,JOSÉ ÁNGEL".encode("latin-1") in data
    assert "Muñoz".encode("latin-1") in data
    assert "Ñ".encode() not in data


def test_characters_outside_latin1_never_crash_and_keep_the_count() -> None:
    order = _order(doctor="O’Brien “Dr” 😀 Ŵ", comment="ok 👍")
    lines = _lines(render(HEADER, [order]))
    patient = next(line for line in lines if line.startswith("P "))
    fields = patient[2:].split(";")
    assert len(fields) == 76
    assert fields[PACIENTES_COLUMNS.index("Medico")] == 'O\'Brien "Dr"  W'
    assert "C ok " in lines


def test_separators_and_newlines_inside_values_are_sanitized() -> None:
    order = _order(credential="12;34\r\n56", doctor="Pérez;\nAna")
    lines = _lines(render(HEADER, [order]))
    patient = next(line for line in lines if line.startswith("P "))
    fields = patient[2:].split(";")
    assert len(fields) == 76
    assert fields[PACIENTES_COLUMNS.index("Carnet")] == "12,34 56"
    assert fields[PACIENTES_COLUMNS.index("Medico")] == "Pérez, Ana"


def test_comment_newlines_become_the_crlf_literal() -> None:
    lines = _lines(render(HEADER, _golden_orders()))
    assert "C Pidió turno a domicilio{CrLf}Timbre 2°B, portón negro" in lines


def test_own_numbering_has_no_branch_prefix() -> None:
    lines = _lines(render(HEADER, [_order()]))
    patient = next(line for line in lines if line.startswith("P "))[2:].split(";")
    assert patient[0] == "1001"
    assert patient[PACIENTES_COLUMNS.index("Sucursal")] == "0"
    assert patient[PACIENTES_COLUMNS.index("ImportNumOrig")] == "1001"


def test_branch_numbering_prefixes_the_patient_not_the_practices() -> None:
    lines = _lines(render(HEADER, [_order(numero=29, sucursal=90)]))
    patient = next(line for line in lines if line.startswith("P "))[2:].split(";")
    practice = next(line for line in lines if line.startswith("D "))[2:].split(";")
    assert patient[0] == "90-29"
    assert patient[PACIENTES_COLUMNS.index("Sucursal")] == "90"
    assert patient[PACIENTES_COLUMNS.index("ImportNumOrig")] == "90-29"
    assert practice[:2] == ["29", "90"]


def test_our_order_id_goes_in_id_otro_sistema() -> None:
    lines = _lines(render(HEADER, [_order()]))
    patient = next(line for line in lines if line.startswith("P "))[2:].split(";")
    assert patient[PACIENTES_COLUMNS.index("IDOtroSistema")] == (
        "7f1c2a9e-0000-4000-8000-000000000001"
    )


def test_practices_carry_their_position() -> None:
    lines = _lines(render(HEADER, [_order()]))
    practices = [line[2:].split(";") for line in lines if line.startswith("D ")]
    order = DETERMINACIONES_COLUMNS.index("Orden")
    assert [(p[2], p[order]) for p in practices] == [("HEM", "1"), ("GLU", "2")]


def test_a_practice_without_abrev_holds_the_whole_order() -> None:
    order = _order(practices=(ExportPractice("hemograma", "HEM"), ExportPractice("ácido x", None)))
    assert held_reasons(order) == ["practice without LabWin code: ácido x"]
    with pytest.raises(ValueError):
        render(HEADER, [order])


def test_a_missing_insurer_code_holds_the_order() -> None:
    order = _order(mutual=None)
    assert held_reasons(order) == ["insurer without LabWin code"]
    with pytest.raises(ValueError):
        render(HEADER, [order])


def test_an_order_without_practices_is_held() -> None:
    assert held_reasons(_order(practices=())) == ["no practices"]


def test_a_complete_order_is_not_held() -> None:
    assert held_reasons(_order()) == []


def test_parse_reads_back_what_render_wrote() -> None:
    data = render(HEADER, _golden_orders())
    assert serialize(parse(data)) == data


@pytest.mark.skipif(not SAMPLE.exists(), reason="local/labwin_sample.txt is not present")
def test_the_real_export_has_our_structure() -> None:
    # The sample reached us re-encoded (UTF-8); the structure is what counts.
    data = SAMPLE.read_bytes()
    parsed = parse(data, encoding="utf-8")
    assert parsed.pacientes_columns == PACIENTES_COLUMNS
    assert parsed.determinaciones_columns == DETERMINACIONES_COLUMNS
    for kind, fields in parsed.records:
        if kind == "P":
            assert len(fields) == 76
        elif kind == "D":
            assert len(fields) == 20
    assert serialize(parsed, encoding="utf-8") == data
