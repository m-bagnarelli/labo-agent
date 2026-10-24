"""Intake: turn a validated order into the exact `POST /Pacientes` payload.

Pure function — validated data and extraction in, the documented LabWin write
payload out (docs/labwin-api.md "Create order"). Nothing here decides or
persists; the caller (the `labwin_create_order` outbox item, run by
`DeskEngine.process_write` in `services/desk/engine.py`) builds the payload
with this and sends it.

Field mapping:
- `HClin` = the patient's document number from the form (typed beats OCR;
  identity = TipoDoc 0/DNI + HClin).
- `Mutual` = the ObraSoc number the gates resolved (`validated_data.mutual`).
- `Medico`/`NumMedico` = the referring doctor, best-effort (null code allowed).
- `Determinaciones` = only the practices the gates matched, keyed by `Abrev`.
- `Telefono` = the patient's WhatsApp number (the only phone we know).
- `Sexo` is intentionally omitted: the order photo does not carry it, and the
  mock/LabWin contract does not demand it in the create body.

`TrajoMuestra` is `"0"`: the patient registers remotely and comes to the lab
later to have the sample drawn (the closing message says "acercate"); the
sample is not in hand at registration time.
"""

from app.domain.order import OrderExtraction


def _determinaciones(practices: list[dict]) -> list[dict]:
    """One LabWin line per abbreviation. Synonym rows in the mock (plaquetas
    → HEM) must not POST the same Abrev twice. Case is part of it: LabWin has
    APB and APb as two practices (ADR 0071)."""
    seen: set[str] = set()
    rows: list[dict] = []
    for practice in practices:
        abbrev = str(practice["abbreviation"]).strip()
        if not abbrev or abbrev in seen:
            continue
        seen.add(abbrev)
        rows.append(
            {
                "Abrev": abbrev,
                "Facturar": "1",
                "Informar": "1",
                "TrajoMuestra": "0",
            }
        )
    return rows


def build_pacientes_payload(
    *,
    extraction: OrderExtraction,
    validated_data: dict,
    dni: str | None,
    wa_phone: str,
    include_doctor: bool = True,
) -> dict:
    """The `POST /Pacientes` body for one confirmed order.

    `include_doctor=False` is the sin-orden path (ADR 0034): there is no
    referring physician to send.
    """
    mutual = validated_data.get("mutual") or {}
    practices = [
        p
        for p in (validated_data.get("practices") or [])
        if p.get("status") == "matched" and p.get("abbreviation")
    ]
    doctor = validated_data.get("doctor") or {}
    dni = dni or extraction.document_number
    payload = {
        "Table": "Pacientes",
        "TipoDoc": "0",
        "HClin": dni,
        "Nombre": extraction.patient_full_name,
        "FNacim": extraction.birth_date,
        "Mutual": mutual.get("obrasoc_numero"),
        "Carnet": extraction.credential_number,
        "Telefono": wa_phone,
        "Determinaciones": _determinaciones(practices),
    }
    if include_doctor:
        payload["Medico"] = extraction.doctor_name
        payload["NumMedico"] = doctor.get("num_medico")
    else:
        payload["Medico"] = None
        payload["NumMedico"] = None
    return payload
