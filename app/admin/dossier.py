"""The dossier as the operator reads it, by topic (ADR 0080).

The detail endpoint already returns the raw pieces — request slots, the
order's vision output and gate report, the LabWin write — shaped like the
tables they come from. This module folds them into what Administración asks
of a case: who the patient is, which coverage, which studies went (or will
go) to LabWin, and what happened with the alta. Each fact appears once; the
panel only paints it. Codes, not Spanish: operator copy lives in `admin-ui`.

Pure: no I/O. `get_conversation` loads, this composes.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.domain.form import IntakeForm, RequestKind
from app.models import Order

StudyStatus = Literal[
    "resolved",  # the line is these LabWin practices
    "included",  # every practice of the line is already on an earlier line (ADR 0079)
    "to_resolve",  # several practices fit; a person picks (ADR 0071/0073)
    "not_in_nomen",  # nothing in LabWin's nomenclator fits
    "removed",  # an operator took the line off the request (ADR 0073)
    "administrative",  # not a study (a diagnosis, a note); omitted by the gates
    "not_offered",  # the laboratory does not do it (an ecografía); never loaded
    "unchecked",  # read, but the gates have not run yet
]

# Gate items the dossier shows in their own section, not as findings.
_OWN_SECTION_ITEMS = frozenset({"practice", "doctor"})

_GATE_STATUS: dict[str, StudyStatus] = {
    "ambiguous": "to_resolve",
    "unknown": "not_in_nomen",
    "skipped": "administrative",
    "not_offered": "not_offered",
}


class DossierPracticeOut(BaseModel):
    abbreviation: str | None = None
    name: str | None = None


class DossierStudyOut(BaseModel):
    as_written: str
    status: StudyStatus
    practices: list[DossierPracticeOut] = Field(default_factory=list)


class DossierPatientOut(BaseModel):
    name: str | None = None
    document_type: str | None = None
    document: str | None = None
    birth_date: str | None = None
    credential: str | None = None


class DossierCoverageOut(BaseModel):
    # As the order says it; the coverage-sheet row it settled on; its ObraSoc code.
    read: str | None = None
    sheet: str | None = None
    labwin_code: str | None = None
    particular: bool = False
    # The gate's verdict (matched | not_found | …); null before the gates ran.
    status: str | None = None


class DossierDoctorOut(BaseModel):
    name: str
    # matched | not_found | ambiguous …; null before the gates ran.
    status: str | None = None


class DossierAltaOut(BaseModel):
    protocol: str | None = None
    sede: str | None = None
    # success | failed | preingreso | paused; null while nothing was written.
    write_status: str | None = None
    doctor: DossierDoctorOut | None = None
    order_date: str | None = None
    # Lines of the order the vision could not read (confirmed at the counter).
    unread_lines: int = 0
    # Order fields the vision marked illegible, as it names them.
    illegible: list[str] = Field(default_factory=list)


class DossierOut(BaseModel):
    # order_photo | estudio_sin_orden | null (nothing asked yet)
    kind: str | None = None
    patient: DossierPatientOut
    coverage: DossierCoverageOut
    studies: list[DossierStudyOut]
    alta: DossierAltaOut
    # Gate findings other than practices and doctor, verbatim ({item, level,
    # detail}). `live` says whether they still block (the case is open) or are
    # history (done, or finalized by an operator).
    findings: list[dict] = Field(default_factory=list)
    live: bool = True
    # What the open request still needs (`requests.needed`: order_photo,
    # practices, insurer, sede_id, dni); empty once it is done or handed off
    # for good.
    missing: list[str] = Field(default_factory=list)


def build_dossier(
    *,
    order: Order | None,
    form: IntakeForm | None,
    sede_name: str | None,
    write_status: str | None,
    resolution_protocol: str | None,
    live: bool,
    needed: list[str] | None = None,
) -> DossierOut:
    extraction = (order.extraction if order is not None else None) or {}
    validated = (order.validated_data if order is not None else None) or {}
    kind = form.kind.value if form is not None and form.kind is not None else None
    if kind is None and order is not None:
        kind = RequestKind.ORDER_PHOTO.value

    doctor = validated.get("doctor") if isinstance(validated.get("doctor"), dict) else None
    doctor_name = _text(doctor.get("name")) if doctor else None
    doctor_name = doctor_name or _text(extraction.get("doctor_name"))

    return DossierOut(
        kind=kind,
        patient=DossierPatientOut(
            name=_text(extraction.get("patient_full_name")),
            document_type=_text(extraction.get("document_type")),
            document=(_text(form.value("dni")) if form is not None else None)
            or _text(extraction.get("document_number")),
            birth_date=_text(extraction.get("birth_date")),
            credential=_text(extraction.get("credential_number")),
        ),
        coverage=_coverage(extraction, validated, form),
        studies=_studies(extraction, validated, form, kind),
        alta=DossierAltaOut(
            protocol=(order.labwin_numero if order is not None else None) or resolution_protocol,
            sede=sede_name,
            write_status=write_status,
            doctor=(
                DossierDoctorOut(name=doctor_name, status=doctor.get("status") if doctor else None)
                if doctor_name
                else None
            ),
            order_date=_text(extraction.get("order_date")),
            unread_lines=int(extraction.get("unread_practice_count") or 0),
            illegible=[str(f) for f in extraction.get("illegible_fields") or [] if f],
        ),
        findings=[
            f
            for f in validated.get("report") or []
            if isinstance(f, dict) and f.get("item") not in _OWN_SECTION_ITEMS
        ],
        live=live,
        missing=list(needed or []) if live else [],
    )


def _coverage(extraction: dict, validated: dict, form: IntakeForm | None) -> DossierCoverageOut:
    mutual = validated.get("mutual") if isinstance(validated.get("mutual"), dict) else {}
    particular = (form is not None and form.is_particular()) or validated.get("particular") is True
    return DossierCoverageOut(
        read=_text(extraction.get("insurer_name")),
        sheet=(_text(form.value("insurer")) if form is not None else None)
        or _text(mutual.get("name")),
        labwin_code=_text(mutual.get("labwin_code")),
        particular=particular,
        status=_text(mutual.get("status")),
    )


def _studies(
    extraction: dict, validated: dict, form: IntakeForm | None, kind: str | None
) -> list[DossierStudyOut]:
    removed = (
        {p.as_written for p in form.practice_list(include_removed=True) if p.removed}
        if form is not None
        else set()
    )
    if kind == RequestKind.WALK_IN.value and form is not None:
        return _from_form(form, removed)
    rows = [r for r in validated.get("practices") or [] if isinstance(r, dict)]
    if rows:
        studies = _from_gates(rows)
    else:
        studies = [
            DossierStudyOut(as_written=name, status="unchecked")
            for p in extraction.get("practices") or []
            if isinstance(p, dict) and (name := _text(p.get("name")))
        ]
    # The gates skip a removed line; show it, where the order has it.
    seen = {s.as_written for s in studies}
    order_lines = [
        _text(p.get("name")) for p in extraction.get("practices") or [] if isinstance(p, dict)
    ]
    for line in order_lines:
        if line and line in removed and line not in seen:
            studies.append(DossierStudyOut(as_written=line, status="removed"))
            seen.add(line)
    for study in studies:
        if study.as_written in removed:
            study.status, study.practices = "removed", []
    if order_lines:
        rank = {line: i for i, line in reversed(list(enumerate(order_lines))) if line}
        studies.sort(key=lambda s: rank.get(s.as_written, len(rank)))
    return studies


def _from_gates(rows: list[dict]) -> list[DossierStudyOut]:
    """One study per order line: the gate writes one row per practice under
    the same `as_written` (ADR 0079). A line whose practices all came with an
    earlier line is `included` — LabWin gets each practice once."""
    lines: dict[str, list[dict]] = {}
    for row in rows:
        lines.setdefault(str(row.get("as_written") or "").strip(), []).append(row)
    sent: set[str] = set()
    out: list[DossierStudyOut] = []
    for as_written, group in lines.items():
        statuses = {str(r.get("status") or "") for r in group}
        if statuses == {"matched"}:
            practices = _practices(group)
            abbrevs = {p.abbreviation for p in practices if p.abbreviation}
            status: StudyStatus = "included" if abbrevs and abbrevs <= sent else "resolved"
            sent |= abbrevs
            out.append(DossierStudyOut(as_written=as_written, status=status, practices=practices))
            continue
        worst = next(
            (s for s in ("unknown", "ambiguous", "not_offered", "skipped") if s in statuses), None
        )
        out.append(
            DossierStudyOut(
                as_written=as_written,
                status=_GATE_STATUS.get(worst or "", "unchecked"),
                practices=_practices(
                    [r for r in group if r.get("status") == "ambiguous"], "candidates"
                ),
            )
        )
    return out


def _from_form(form: IntakeForm, removed: set[str]) -> list[DossierStudyOut]:
    """A walk-in's studies, as resolved in chat (no order, no gate report)."""
    out: list[DossierStudyOut] = []
    lines: dict[str, list] = {}
    for p in form.practice_list(include_removed=True):
        lines.setdefault(p.as_written, []).append(p)
    for as_written, group in lines.items():
        if as_written in removed:
            out.append(DossierStudyOut(as_written=as_written, status="removed"))
            continue
        chosen = [p for p in group if p.abbreviation]
        if chosen:
            out.append(
                DossierStudyOut(
                    as_written=as_written,
                    status="resolved",
                    practices=[
                        DossierPracticeOut(abbreviation=p.abbreviation, name=p.name) for p in chosen
                    ],
                )
            )
            continue
        candidates = [c for p in group for c in p.candidates if isinstance(c, dict)]
        out.append(
            DossierStudyOut(
                as_written=as_written,
                status="to_resolve" if candidates else "not_in_nomen",
                practices=[
                    DossierPracticeOut(
                        abbreviation=_text(c.get("abbreviation")), name=_text(c.get("name"))
                    )
                    for c in candidates
                ],
            )
        )
    return out


def _practices(rows: list[dict], key: str | None = None) -> list[DossierPracticeOut]:
    """Distinct practices of a line, in order. With `key`, from each row's
    candidate list instead of the row itself."""
    out: list[DossierPracticeOut] = []
    seen: set[str] = set()
    for row in rows:
        items = row.get(key) if key else [row]
        for item in items or []:
            if not isinstance(item, dict):
                continue
            abbreviation = _text(item.get("abbreviation"))
            if abbreviation in seen:
                continue
            if abbreviation:
                seen.add(abbreviation)
            out.append(DossierPracticeOut(abbreviation=abbreviation, name=_text(item.get("name"))))
    return out


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
