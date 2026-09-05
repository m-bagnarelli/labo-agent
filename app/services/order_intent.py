"""Deterministic detection of order-upload intent in patient text.

The LLM proposes, the code disposes (AGENTS.md principle 1): whether a message
announces a medical order — and should therefore invite the patient to upload
a photo and move to ESPERANDO_ORDEN — is decided here by curated patterns,
never by the model. Mirrors the approach of app/services/security.py.

Patterns are deliberately small and conservative: a false positive hijacks a
legitimate small-talk turn, so the real staging conversations are the negative
test fixtures.
"""

from app.providers.knowledge import normalize

# Complete phrases that announce an order to upload, verbatim on the
# accent-insensitive, case-insensitive, collapsed text.
_ORDER_PHRASES = (
    "tengo una orden",
    "tengo la orden",
    "tengo orden",
    "tengo un pedido",
    "tengo el pedido",
    "me dieron una orden",
    "me dieron la orden",
    "me dieron orden",
    "me dieron un pedido",
    "me dieron el pedido",
    "mandar la orden",
    "mandar una orden",
    "mando la orden",
    "mando una orden",
    "subir la orden",
    "subir una orden",
    "cargar la orden",
    "cargar una orden",
    "cargar orden",
    "orden medica",
    "pedido medico",
)

# "hacerme/sacarme/realizarme" must co-occur with a target to count: the
# patient states they are *doing* the analysis, not asking about it
# ("¿hacen análisis de orina?" never matches — no intent verb).
_INTENT_VERBS = ("hacerme", "sacarme", "realizarme")
_INTENT_TARGETS = (
    "analisis",
    "analisis de sangre",
    "estudios",
    "estudio",
    "orden",
    "pedido",
    "sangre",
)


def detect_order_intent(text: str) -> bool:
    """Whether the message announces a medical order the patient wants to
    upload. Deterministic; used to invite the photo and move to
    ESPERANDO_ORDEN."""
    query = normalize(text)
    if not query:
        return False
    for phrase in _ORDER_PHRASES:
        if phrase in query:
            return True
    if any(verb in query for verb in _INTENT_VERBS) and any(
        target in query for target in _INTENT_TARGETS
    ):
        return True
    return False
