"""Gate tests (F3.2): pure — extraction + table rows in, a report out. No DB,
no LabWin, no fakes beyond canned rows. Determinism and conservatism are the
point: ambiguous names are unknown, an unknown practice or insurer blocks, an
unknown doctor never does."""

from app.domain.order import ExtractedPractice, OrderExtraction
from app.providers.knowledge import CoverageEntry
from app.services.gates import run_gates

NOMEN = [
    {"Abrev": "GLU", "Nombre": "GLUCEMIA", "Codigo": "660006", "Precio": "3200"},
    {"Abrev": "COL", "Nombre": "COLESTEROL TOTAL", "Codigo": "660010", "Precio": "3400"},
    {"Abrev": "HDL", "Nombre": "COLESTEROL HDL", "Codigo": "660011", "Precio": "4100"},
    {"Abrev": "HEM", "Nombre": "HEMOGRAMA", "Codigo": "660030", "Precio": "5000"},
]
OBRASOC = [
    {"Numero": "1", "Nombre": "PARTICULAR"},
    {"Numero": "12", "Nombre": "OBRA SOCIAL DE EMPLEADOS DE COMERCIO"},
    {"Numero": "210", "Nombre": "OBRA SOCIAL DEL PERSONAL RURAL"},
]
MEDICOS = [
    {"Numero": "1", "Nombre": "PARTICULAR"},
    {"Numero": "12", "Nombre": "ALVAREZ, MARTIN"},
]


def entry(**overrides) -> CoverageEntry:
    defaults = {
        "name": "OSDE 210",
        "acronym": "OSDE",
        "labwin_code": "210",
        "accepts_photo_order": True,
    }
    defaults.update(overrides)
    return CoverageEntry(**defaults)


def extraction(practices=None, doctor_name="ALVAREZ, MARTIN") -> OrderExtraction:
    return OrderExtraction(
        is_medical_order=True,
        patient_full_name="PÉREZ, JUAN",
        document_number="30123456",
        insurer_name="OSDE 210",
        doctor_name=doctor_name,
        practices=practices
        or [
            ExtractedPractice(name="Glucemia", abbreviation="GLU"),
            ExtractedPractice(name="Colesterol Total", abbreviation="COL"),
        ],
    )


def run(
    practices=None, doctor_name="ALVAREZ, MARTIN", cov=None, nomen=None, obrasoc=None, medicos=None
):
    return run_gates(
        extraction(practices, doctor_name),
        cov or entry(),
        nomen_rows=nomen if nomen is not None else NOMEN,
        obrasoc_rows=obrasoc if obrasoc is not None else OBRASOC,
        medicos_rows=medicos if medicos is not None else MEDICOS,
    )


async def test_happy_path_passes_and_maps_everything():
    report = run()
    assert report.critical is False
    assert report.findings == []
    assert report.validated_data["mutual"] == {
        "obrasoc_numero": "210",
        "name": "OBRA SOCIAL DEL PERSONAL RURAL",
        "labwin_code": "210",
        "status": "matched",
    }
    assert report.validated_data["practices"] == [
        {
            "as_written": "Glucemia",
            "abbreviation": "GLU",
            "codigo": "660006",
            "name": "GLUCEMIA",
            "status": "matched",
        },
        {
            "as_written": "Colesterol Total",
            "abbreviation": "COL",
            "codigo": "660010",
            "name": "COLESTEROL TOTAL",
            "status": "matched",
        },
    ]
    assert report.validated_data["doctor"] == {
        "name": "ALVAREZ, MARTIN",
        "num_medico": "12",
        "status": "matched",
    }


async def test_practice_matched_by_name_without_abbreviation():
    report = run(practices=[ExtractedPractice(name="GLUCEMIA DE AYUNO")])
    assert report.critical is False
    assert report.validated_data["practices"][0]["codigo"] == "660006"


async def test_unknown_practice_is_critical():
    report = run(practices=[ExtractedPractice(name="PRACTICA INVENTADA")])
    assert report.critical is True
    assert report.validated_data["practices"][0]["status"] == "unknown"
    assert any(f["level"] == "critical" and f["item"] == "practice" for f in report.findings)


async def test_ambiguous_practice_name_is_unknown_not_guessed():
    """'COLESTEROL' alone matches both COL and HDL rows: never guess."""
    report = run(practices=[ExtractedPractice(name="Colesterol")])
    assert report.critical is True
    assert report.validated_data["practices"][0]["status"] == "unknown"


async def test_missing_labwin_code_is_critical():
    report = run(cov=entry(labwin_code=""))
    assert report.critical is True
    assert report.validated_data["mutual"]["status"] == "missing_labwin_code"
    assert any(f["level"] == "critical" and f["item"] == "insurer" for f in report.findings)


async def test_insurer_code_not_in_obrasoc_is_critical():
    report = run(cov=entry(labwin_code="999"))
    assert report.critical is True
    assert report.validated_data["mutual"]["status"] == "not_found"


async def test_photo_order_not_accepted_is_critical():
    report = run(cov=entry(accepts_photo_order=False))
    assert report.critical is True
    assert report.validated_data["photo_order_accepted"] is False
    assert any(f["level"] == "critical" and f["item"] == "photo_order" for f in report.findings)


async def test_unknown_doctor_is_warn_not_critical():
    report = run(doctor_name="DR. FULANO")
    assert report.critical is False
    assert report.validated_data["doctor"] == {
        "name": "DR. FULANO",
        "num_medico": None,
        "status": "not_found",
    }
    assert any(f["level"] == "warn" and f["item"] == "doctor" for f in report.findings)


async def test_absent_doctor_is_best_effort():
    report = run(doctor_name=None)
    assert report.critical is False
    assert report.validated_data["doctor"]["status"] == "absent"
    assert not any(f["item"] == "doctor" for f in report.findings)
