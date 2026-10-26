"""Studies the laboratory does not do (the biochemist, 2026-10-24).

Two kinds, kept apart on purpose (Mariano, 2026-10-26: the catalog holds only
what LabWin has):

- what is not a clinical analysis — imaging, cardiology, a marrow puncture.
  No laboratory of análisis clínicos does them, and LabWin does not list them,
  or lists other practices under their short names (ECO is esterified
  cholesterol, ECG is ECHO IgG). A fixed list here, by word family, checked
  before the nomenclator so «eco» never reads as ECO;
- a LabWin practice this laboratory does not do (PPD): a flag on the catalog
  practice.

Pure: a name in, the kind of study out.
"""

from __future__ import annotations

from app.providers.knowledge import normalize

# (plural the patient reads, word prefixes, whole words).
_OUTSIDE_THE_LAB: tuple[tuple[str, tuple[str, ...], frozenset[str]], ...] = (
    ("ecografías", ("ecograf", "ecodoppler", "ecocardiogra"), frozenset({"eco", "ecos"})),
    ("electrocardiogramas", ("electrocardiogra",), frozenset({"ecg", "ekg"})),
    ("Holter", ("holter",), frozenset()),
    ("radiografías", ("radiograf",), frozenset({"rx", "placa", "placas"})),
    ("mielogramas", ("mielogra",), frozenset()),
    ("tomografías", ("tomograf",), frozenset()),
    ("resonancias", ("resonancia",), frozenset()),
    ("mamografías", ("mamograf",), frozenset()),
)


def outside_the_lab(name: str | None) -> str | None:
    """The kind of study `name` is when it is not a clinical analysis
    («ecografías»), or None."""
    words = "".join(ch if ch.isalnum() else " " for ch in normalize(name or "")).split()
    for label, prefixes, whole in _OUTSIDE_THE_LAB:
        if any(word in whole or word.startswith(prefixes) for word in words):
            return label
    return None
