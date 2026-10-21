"""Patient data out of telemetry (ADR 0092).

One redactor for every channel that ships data out of the process: Langfuse
(the client's ``mask`` hook), Sentry (``before_send``) and the Slack report
transcript. It masks:

- phone numbers (WhatsApp ids, Argentine phones) as ``[tel]``;
- every other digit run as ``[num]`` — a DNI, a credential, a birth date —
  tolerating the dots and spaces written inside one number ("30.111.222");
- the patient-identifying fields of the vision output (``IDENTITY_FIELDS``)
  as ``[redacted]``, both as dict keys and inside JSON text (a vision reply
  that did not parse goes to Langfuse as raw text).

UUIDs stay readable: they are the correlation keys (conversation, request),
not personal data. Study and insurer names, tool names and model metadata
are not touched; free-text names a patient types in a message cannot be
recognized and are not masked (ADR 0092 says why that is acceptable).
"""

import re
from typing import Any

# WhatsApp ids and Argentine phones: 10-15 digits, optional +, ignoring spaces/dashes.
_PHONE_RE = re.compile(r"\+?\d[\d\s\-]{8,14}\d")

# Any digit run, tolerating the dots/spaces Argentines write inside one
# number ("30.111.222"), so a DNI is masked whole.
_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")

# A phone the phone pattern only partly covered leaves `[tel] [num]`.
_PHONE_TAIL_RE = re.compile(r"\[tel\](?:[\s\-]*\[num\])+")

_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)

# `OrderExtraction` fields that identify the patient (or name their doctor).
IDENTITY_FIELDS = frozenset(
    {
        "patient_full_name",
        "document_number",
        "credential_number",
        "birth_date",
        "doctor_name",
    }
)
REDACTED = "[redacted]"

# `"patient_full_name": "PEREZ, JUAN"` inside JSON text, or single-quoted
# in a dict repr (an exception message); closing quote optional: a reply cut
# by max_tokens ends mid-value.
_IDENTITY_JSON_RE = re.compile(
    r"""(["'](?:"""
    + "|".join(sorted(IDENTITY_FIELDS))
    + r""")["']\s*:\s*)(?:"(?:[^"\\]|\\.)*"?|'(?:[^'\\]|\\.)*'?)"""
)


def mask_digit_runs(data: Any) -> Any:
    """Replace every digit run with `[num]`, recursively. For payloads kept
    for operators (turn_debug), where a DNI must never be stored in clear."""
    if isinstance(data, str):
        return _DIGIT_RUN_RE.sub("[num]", data)
    if isinstance(data, dict):
        return {key: mask_digit_runs(value) for key, value in data.items()}
    if isinstance(data, list):
        return [mask_digit_runs(item) for item in data]
    return data


def _mask_numbers(text: str) -> str:
    """Phones as `[tel]`, every other digit run as `[num]`."""
    return _PHONE_TAIL_RE.sub("[tel]", _DIGIT_RUN_RE.sub("[num]", _PHONE_RE.sub("[tel]", text)))


def _redact_identity_value(match: re.Match) -> str:
    """Keep the key and the value's quote style; replace the value."""
    quote = match.group(0)[len(match.group(1))]
    return f"{match.group(1)}{quote}{REDACTED}{quote}"


def redact_text(text: str) -> str:
    """Phones as `[tel]`, other digit runs as `[num]`, identity fields inside
    JSON text as `[redacted]`; UUIDs kept whole."""
    text = _IDENTITY_JSON_RE.sub(_redact_identity_value, text)
    parts: list[str] = []
    last = 0
    for match in _UUID_RE.finditer(text):
        parts.append(_mask_numbers(text[last : match.start()]))
        parts.append(match.group())
        last = match.end()
    parts.append(_mask_numbers(text[last:]))
    return "".join(parts)


def redact(data: Any) -> Any:
    """``redact_text`` on every string, recursively through dicts, lists and
    tuples; a non-empty value under an ``IDENTITY_FIELDS`` key becomes
    ``[redacted]`` (null stays null, so a trace still shows what was read).

    Also the Langfuse ``mask`` hook, which calls it as ``mask(data=...)``.
    """
    if isinstance(data, str):
        return redact_text(data)
    if isinstance(data, dict):
        return {
            key: (REDACTED if key in IDENTITY_FIELDS and value not in (None, "") else redact(value))
            for key, value in data.items()
        }
    if isinstance(data, list | tuple):
        return [redact(item) for item in data]
    return data
