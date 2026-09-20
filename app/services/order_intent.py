"""Deterministic detection of order-upload intent in patient text.

The LLM proposes, the code disposes (AGENTS.md principle 1): whether a message
announces a medical order — and should therefore invite the patient to upload
a photo and open an order_photo request — is decided here by curated patterns,
never by the model. Mirrors the approach of app/services/security.py.

Patterns are deliberately small and conservative: a false positive hijacks a
legitimate small-talk turn, so the real staging conversations are the negative
test fixtures.

`detect_order_negation` is the increment-0 fix for the bug that started the
mostrador redesign (see docs/adr/0029-jev-shadow-and-order-negation-veto.md):
"tengo orden" is a substring of "no tengo orden", so the photo invite used to
fire on a patient who had just said they had no order. The negation check
always wins over `_ORDER_PHRASES`, even when both would otherwise match the
same message.
"""

from app.providers.knowledge import normalize

# Complete phrases that state the patient does NOT have a medical order (or is
# paying out of pocket instead of bringing one). Checked first and always wins
# over `_ORDER_PHRASES`: "no tengo orden" contains "tengo orden" verbatim, so
# without this veto the photo invite fired on the exact patient it must not.
# Deliberately small — "por mi cuenta" and "x mi cuenta" only fire in this
# context (a message the flow was about to read as an order announcement),
# not standalone, so the false-positive surface stays narrow.
_NEGATION_PHRASES = (
    "no tengo orden",
    "no tengo la orden",
    "no tengo una orden",
    "no tengo pedido",
    "no tengo el pedido",
    "no tengo un pedido",
    "sin orden",
    "sin la orden",
    "sin pedido",
    "no me dieron orden",
    "no me dieron la orden",
    "no me dieron pedido",
    "no me dieron el pedido",
    "no me dieron un pedido",
    "no cuento con orden",
    "no cuento con la orden",
    "no tengo orden medica",
    "no tengo la orden medica",
    "por mi cuenta",
    "x mi cuenta",
)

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


def detect_order_negation(text: str) -> bool:
    """Whether the message states the patient does NOT have a medical order
    (or is paying out of pocket instead). Deterministic; vetoes the photo
    invite even when `detect_order_intent` would otherwise match the same
    text — see `_NEGATION_PHRASES`."""
    query = normalize(text)
    if not query:
        return False
    return any(phrase in query for phrase in _NEGATION_PHRASES)


def text_without_order_negation(text: str) -> str:
    """Normalized text with order-negation phrases removed.

    Empty means the message was only the `has_order=false` slot ("no tengo
    orden", "no tengo pedido"). A leftover is whatever else they named —
    typically a study — and is not itself a practice until `claimed_practice_names`
    says so (ADR 0037).
    """
    remainder = normalize(text)
    if not remainder:
        return ""
    for phrase in sorted(_NEGATION_PHRASES, key=len, reverse=True):
        remainder = remainder.replace(phrase, " ")
    return " ".join(remainder.split())


def detect_order_intent(text: str) -> bool:
    """Whether the message announces a medical order the patient wants to
    upload. Deterministic; used to invite the photo and open an
    order_photo request.

    Checks the negation veto first: "no tengo orden" contains "tengo orden"
    verbatim, so without this the photo invite fired on the exact patient it
    must not (docs/adr/0029-jev-shadow-and-order-negation-veto.md).
    """
    query = normalize(text)
    if not query:
        return False
    if detect_order_negation(text):
        return False
    for phrase in _ORDER_PHRASES:
        if phrase in query:
            return True
    if any(verb in query for verb in _INTENT_VERBS) and any(
        target in query for target in _INTENT_TARGETS
    ):
        return True
    return False
