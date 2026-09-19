"""Digit redaction for replay output.

Conversations carry DNI numbers and WhatsApp phone ids — both PHI-adjacent.
Masked by default everywhere replay output is written (Markdown, CSV,
stdout summary); `--unmask` is for a developer reading their own local run
against a fixture or their own test conversation, never for anything that
leaves the machine.
"""

import re

# 2+ contiguous digits: long enough to catch a DNI (7-8), a phone (10-13) and
# any run in between, short enough to leave "sí", a lone confirmation digit
# ("2") or a single-digit sede reference unmasked — none of those identify
# anyone. Mirrors the intent of app.services.inbound._DIGIT_RUN_RE without
# reaching into that private module for a formatting helper.
_DIGIT_RUN_RE = re.compile(r"\d{2,}")


def redact_digits(text: str | None) -> str | None:
    """Replace every run of 2+ digits with same-length bullets. None-safe so
    callers can redact optional fields without a None check at every call
    site."""
    if text is None:
        return None
    return _DIGIT_RUN_RE.sub(lambda m: "•" * len(m.group()), text)


def maybe_redact(text: str | None, *, unmask: bool) -> str | None:
    """`redact_digits` unless the caller opted out with `--unmask`."""
    return text if unmask else redact_digits(text)
