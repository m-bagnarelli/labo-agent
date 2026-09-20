"""Select curated sede hours by a weekday the patient named.

Opening-hours strings on the tenant sedes are inherited (AGENTS.md principle
4): this module never invents a schedule. A named weekday only chooses which
sedes — and which clause of a comma-separated string — already cover that
day, including Spanish ranges like "Lunes a viernes".
"""

from __future__ import annotations

import re

from app.providers.knowledge import normalize

# Canonical weekday ids, Monday-first, matching Argentine lab copy.
_WEEKDAYS: tuple[str, ...] = (
    "lunes",
    "martes",
    "miercoles",
    "jueves",
    "viernes",
    "sabado",
    "domingo",
)

_DISPLAY: dict[str, str] = {
    "lunes": "lunes",
    "martes": "martes",
    "miercoles": "miércoles",
    "jueves": "jueves",
    "viernes": "viernes",
    "sabado": "sábado",
    "domingo": "domingo",
}

# Full names and plurals only. Abbreviations ("sab", "lun") are too short for
# free-text patient messages.
_WEEKDAY_RE = re.compile(
    r"\b(lunes|martes|miercoles|jueves|viernes|sabados|sabado|domingos|domingo)\b"
)

_CANON: dict[str, str] = {
    "lunes": "lunes",
    "martes": "martes",
    "miercoles": "miercoles",
    "jueves": "jueves",
    "viernes": "viernes",
    "sabado": "sabado",
    "sabados": "sabado",
    "domingo": "domingo",
    "domingos": "domingo",
}

_RANGE_RE = re.compile(
    r"\b(lunes|martes|miercoles|jueves|viernes|sabado|sabados|domingo|domingos)"
    r"\s+a\s+"
    r"(lunes|martes|miercoles|jueves|viernes|sabado|sabados|domingo|domingos)\b"
)

_HOURS_SPAN_RE = re.compile(r"(de\s+\d.*)$", re.IGNORECASE)


def named_weekday(text: str) -> str | None:
    """The weekday the patient named, accented for copy, or None.

    Exactly one distinct day in the message becomes a filter. Two or more
    ("lunes o sábado") is not a single-day question — the caller lists sedes.
    """
    found = _weekdays_in(text)
    if len(found) != 1:
        return None
    return _DISPLAY[next(iter(found))]


def hours_clause_for_day(opening_hours: str, weekday: str) -> str | None:
    """The inherited clause that covers `weekday`, or None if that day is
    not in the string (including via "lunes a viernes")."""
    wanted = _canon_day(weekday)
    if not wanted or not (opening_hours or "").strip():
        return None
    for clause in opening_hours.split(","):
        clause = clause.strip()
        if not clause:
            continue
        if wanted in _days_in_clause(clause):
            return clause
    return None


def hours_span(clause: str) -> str:
    """Keep the numeric window (`de 8:00 a 11:00`) from a curated clause.

    Falls back to the whole clause when there is no `de <digit>` span, so we
    still quote the tenant string rather than inventing hours.
    """
    text = (clause or "").strip()
    if not text:
        return ""
    match = _HOURS_SPAN_RE.search(text)
    return match.group(1).strip() if match else text


def _weekdays_in(text: str) -> set[str]:
    query = normalize(text)
    if not query:
        return set()
    found: set[str] = set()
    for match in _WEEKDAY_RE.finditer(query):
        found.add(_CANON[match.group(1)])
    return found


def _days_in_clause(clause: str) -> set[str]:
    query = normalize(clause)
    days = _weekdays_in(query)
    range_match = _RANGE_RE.search(query)
    if range_match is None:
        return days
    start = _CANON[range_match.group(1)]
    end = _CANON[range_match.group(2)]
    i = _WEEKDAYS.index(start)
    j = _WEEKDAYS.index(end)
    if i <= j:
        days.update(_WEEKDAYS[i : j + 1])
    return days


def _canon_day(weekday: str) -> str | None:
    return _CANON.get(normalize(weekday))
