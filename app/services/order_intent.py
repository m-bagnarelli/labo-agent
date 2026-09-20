"""Deterministic detection of order-negation in patient text.

The LLM proposes, the code disposes (AGENTS.md principle 1). Whether the
patient said they do **not** have a medical order is a code slot (ADR 0029,
ADR 0042): a small curated list, never the model. That veto still wins over
a photo invite.

The positive phrase dictionary that used to *invite* the photo
(`detect_order_intent`, `_ORDER_PHRASES`, `_INTENT_VERBS`) is gone. Haiku
`TurnIntent.ORDER_PHOTO` plus `decide()` owns that path. Jev stays shadow.
"""

from app.providers.knowledge import normalize

# Complete phrases that state the patient does NOT have a medical order (or is
# paying out of pocket instead of bringing one). "no tengo orden" contains
# "tengo orden" verbatim — without this slot, a leftover positive matcher
# invited a photo of an order the patient had just said they did not have.
# Deliberately small — "por mi cuenta" and "x mi cuenta" only fire as this
# slot, not as a standalone greeting.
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


def detect_order_negation(text: str) -> bool:
    """Whether the message states the patient does NOT have a medical order
    (or is paying out of pocket instead). Deterministic code slot; vetoes
    the photo invite even when Haiku labelled the turn `order_photo`."""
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
