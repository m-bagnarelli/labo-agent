"""Intake tests (F3.3): pure mapping from validated_data + extraction + context
into the documented `POST /Pacientes` payload. No DB, no network."""

from app.domain.order import OrderExtraction
from app.services.intake import build_pacientes_payload

EXTRACTION = OrderExtraction(
    is_medical_order=True,
    patient_full_name="PÉREZ, JUAN CARLOS",
    document_number="30123456",
    birth_date="15-04-1988",
    insurer_name="OSDE 210",
    credential_number="12345/00",
    doctor_name="ALVAREZ, MARTIN",
    practices=[
        {"name": "Glucemia (GLU)", "abbreviation": "GLU"},
        {"name": "Colesterol total", "abbreviation": "COL"},
    ],
)

VALIDATED = {
    "mutual": {
        "obrasoc_numero": "210",
        "name": "OBRA SOCIAL X",
        "labwin_code": "210",
        "status": "matched",
    },
    "practices": [
        {
            "as_written": "Glucemia (GLU)",
            "abbreviation": "GLU",
            "codigo": "660006",
            "name": "GLUCEMIA",
            "status": "matched",
        },
        {
            "as_written": "PRACTICA INVENTADA",
            "abbreviation": None,
            "codigo": None,
            "name": None,
            "status": "unknown",
        },
    ],
    "doctor": {"name": "ALVAREZ, MARTIN", "num_medico": "12", "status": "matched"},
    "photo_order_accepted": True,
    "report": [],
}


def test_build_payload_maps_validated_data_and_extraction():
    payload = build_pacientes_payload(
        extraction=EXTRACTION,
        validated_data=VALIDATED,
        context={"order_document_number": "30123456", "order_sede_id": "centro"},
        wa_phone="5491100000001",
    )

    assert payload["Table"] == "Pacientes"
    assert payload["HClin"] == "30123456"  # patient identity (TipoDoc 0 + HClin)
    assert payload["Nombre"] == "PÉREZ, JUAN CARLOS"
    assert payload["FNacim"] == "15-04-1988"
    assert payload["Mutual"] == "210"  # ObraSoc number from the gates
    assert payload["NumMedico"] == "12"
    assert payload["Carnet"] == "12345/00"
    assert payload["Telefono"] == "5491100000001"  # the WhatsApp number we know


def test_build_payload_only_matched_practices_by_abbreviation():
    payload = build_pacientes_payload(
        extraction=EXTRACTION,
        validated_data=VALIDATED,
        context={},
        wa_phone="5491100000001",
    )
    dets = payload["Determinaciones"]
    assert [d["Abrev"] for d in dets] == ["GLU"]  # unknown practice excluded
    assert dets[0]["Facturar"] == "1"
    assert dets[0]["Informar"] == "1"
    assert dets[0]["TrajoMuestra"] == "0"  # sample comes later, at the lab


def test_build_payload_dni_from_context_wins():
    payload = build_pacientes_payload(
        extraction=EXTRACTION,
        validated_data=VALIDATED,
        context={"order_document_number": "30999888"},  # patient-provided DNI
        wa_phone="5491100000001",
    )
    assert payload["HClin"] == "30999888"
