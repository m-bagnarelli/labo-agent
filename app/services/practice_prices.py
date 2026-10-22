"""The laboratory's particular prices (ADR 0096).

A price belongs to a study as the laboratory's list charges it: one practice,
or several together («UROCULTIVO» = RDC + TIP + ATB). A lookup resolves what
the patient named with the same matcher as an order, and quotes a price only
when the practices it resolved to are exactly a priced set — never a sum of
parts, never an estimate. The amount reaches the patient as code's text,
appended to the reply (principle 4); the model never writes it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ParticularPrice:
    written: str
    amount: int  # whole pesos
    valid_from: date


def prices_key(abbreviations: Iterable[str]) -> str:
    """The set of practices a price is for, order-free: «ATB+RDC+TIP»."""
    return "+".join(sorted({a.strip() for a in abbreviations if a and a.strip()}))


def pesos(amount: int) -> str:
    """$16.500, as Argentines write it."""
    return "$" + f"{amount:,}".replace(",", ".")
