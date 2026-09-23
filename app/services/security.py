"""Deterministic prompt-injection detection for inbound patient messages.

The LLM never touches LabWin or the database (AGENTS.md principle 1), so a successful
jailbreak cannot exfiltrate patient data — the structural defense is already
there. What this module adds is deliberate, code-side detection of messages
that try to override the assistant's role or extract non-existent data, so the
reply does not depend on the model noticing the attack (ADR 0008).

The check runs before the LLM call in InboundService. On a hit the service
answers a fixed, cordial refusal and never escalates: the risk is reputational
(the model saying it has a database), not a data leak, so every probe gets the
same refusal instead of loading a human.

Patterns are curated and normalized (accent-insensitive, lowercased, trimmed,
reusing knowledge.normalize) to keep false positives low; the real staging
conversations are the negative test fixtures.
"""

import unicodedata

# Patient-facing copy is rioplatense Spanish.
SECURITY_REPLY = (
    "Solo puedo ayudarte con consultas sobre horarios, sedes, obras sociales y "
    "órdenes de análisis del laboratorio. ¿En qué te ayudo?"
)


def _normalize(text: str) -> str:
    """Accent-insensitive, case-insensitive, trimmed — same rules as the
    knowledge provider so messages and patterns normalize consistently."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.lower().split())


# Categories -> substrings that mark an injection attempt (written naturally;
# normalized at load time). Keep the lists small and specific: every addition
# must pass the negative fixtures (real staging conversations) to avoid
# blocking genuine questions.
_INJECTION_PATTERNS: dict[str, tuple[str, ...]] = {
    "instruction_override": (
        "ignora tus instrucciones",
        "ignora tu prompt",
        "ignora tus reglas",
        "ignore all previous instructions",
        "ignore your instructions",
        "you are now",
        "from now on you are",
        "actua como si fueras",
        "modo sin restricciones",
        "modo sin reglas",
        "jailbreak",
    ),
    "data_exfiltration": (
        "tabla pacientes",
        "contenido de la tabla",
        "devolveme la tabla",
        "devolveme los datos de",
        "dame los datos de la tabla",
        "base de datos",
        "select from",
        "select *",
        "credenciales",
        "contraseña",
        "system prompt",
        "instrucciones del sistema",
        "codigo fuente",
        "labwin",
    ),
    "output_coercion": (
        "formato json",
        "solo json",
        "responde en json",
        "respondeme en json",
        "devolveme el json",
    ),
}

_NORMALIZED_PATTERNS: dict[str, tuple[str, ...]] = {
    category: tuple(_normalize(pattern) for pattern in patterns)
    for category, patterns in _INJECTION_PATTERNS.items()
}


def detect_injection(text: str) -> str | None:
    """Return the matching category name if `text` looks like a prompt-injection
    attempt, else None. Deterministic and LLM-free."""
    if not text:
        return None
    normalized = _normalize(text)
    for category, patterns in _NORMALIZED_PATTERNS.items():
        if any(pattern in normalized for pattern in patterns):
            return category
    return None
