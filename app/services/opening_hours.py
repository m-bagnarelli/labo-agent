"""Select curated sede hours by a weekday the patient named.

Opening-hours strings on the tenant sedes are inherited (AGENTS.md principle
4): this module never invents a schedule. A named weekday only chooses which
sedes — and which clause of a comma-separated string — already cover that
day, including Spanish ranges like "Lunes a viernes".

``present_opening_hours`` only normalizes how that inherited string is shown
(weekday case, am/pm). It does not change which days are open (ADR 0055).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app.providers.knowledge import normalize

# Argentina has had no daylight saving time since 2009.
_ARGENTINA = timezone(timedelta(hours=-3))
_TODAY_RE = re.compile(r"\bhoy\b")
# «mañana» is tomorrow, except as a time of day: «a la mañana», «de mañana»,
# «esta mañana»; «pasado mañana» is not tomorrow either.
_TOMORROW_RE = re.compile(r"(?<!\bla )(?<!\bde )(?<!\besta )(?<!\bpasado )\bmanana\b")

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

# Patient-facing spelling: lowercase with its accent, as Spanish writes weekdays
# (RAE); only the first word of the text is capitalized. Plurals stay plural.
# Matching is accent-insensitive via ``normalize``.
_PRESENT: dict[str, str] = {
    "lunes": "lunes",
    "martes": "martes",
    "miercoles": "miércoles",
    "jueves": "jueves",
    "viernes": "viernes",
    "sabado": "sábado",
    "sabados": "sábados",
    "domingo": "domingo",
    "domingos": "domingos",
}

_PRESENT_WEEKDAY_RE = re.compile(
    r"\b(lunes|martes|miércoles|miercoles|jueves|viernes|"
    r"sábados|sabados|sábado|sabado|domingos|domingo)\b",
    re.IGNORECASE,
)

# Clock times already written as H:MM. Hour 13+ is left alone (not in the
# LAB DEMO copy). A trailing am/pm is not added twice.
_CLOCK_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b(?!\s*(?:am|pm)\b)", re.IGNORECASE)


def named_weekday(text: str) -> str | None:
    """The weekday the patient named, accented for copy, or None.

    Exactly one distinct day in the message becomes a filter. Two or more
    ("lunes o sábado") is not a single-day question — the caller lists sedes.
    """
    found = _weekdays_in(text)
    if len(found) != 1:
        return None
    return _DISPLAY[next(iter(found))]


def weekday_from_text(text: str, now: datetime) -> str | None:
    """The day a patient's message asks about, for when the model passes
    none: a weekday they named, «hoy» or «mañana» on Argentina's clock. With
    a «¿», only the question names it: «hoy me hice estudios, ¿qué horario
    tienen?» asks no day. Without one, the whole message does."""
    if "¿" in text:
        text = text[text.rindex("¿") :]
    named = named_weekday(text)
    if named is not None:
        return named
    query = normalize(text)
    local = now.astimezone(_ARGENTINA)
    if _TODAY_RE.search(query):
        day = local
    elif _TOMORROW_RE.search(query):
        day = local + timedelta(days=1)
    else:
        return None
    return _DISPLAY[_WEEKDAYS[day.weekday()]]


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


def present_opening_hours(text: str) -> str:
    """Weekday case and am/pm for a curated hours string the patient will read.

    Weekdays are lowercase and only the first letter of the text is uppercase
    (``Lunes a Viernes`` becomes ``Lunes a viernes``; Mariano, 2026-10-28);
    ``7:00`` becomes ``7:00 am``; ``12:00`` becomes ``12:00 pm``. A duration
    such as ``12 horas de ayuno`` has no clock colon, so it is unchanged. Safe
    to call twice.
    """
    if not text:
        return text or ""
    shown = _PRESENT_WEEKDAY_RE.sub(_present_weekday, text)
    shown = shown[:1].upper() + shown[1:]
    return _CLOCK_RE.sub(_suffix_clock, shown)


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


def _present_weekday(match: re.Match[str]) -> str:
    return _PRESENT.get(normalize(match.group(1)), match.group(0))


def _suffix_clock(match: re.Match[str]) -> str:
    hour = int(match.group(1))
    if hour < 1 or hour > 12:
        return match.group(0)
    suffix = "am" if hour < 12 else "pm"
    return f"{match.group(1)}:{match.group(2)} {suffix}"
