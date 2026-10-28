"""Options the patient answers with a tap (ADR 0078).

The model writes the question; the options always come from code: the
coverage sheet, the tenant's sedes, or a fixed pair. Each option carries the
exact text a tap sends back (`reply`), so the next turn reads it as if the
patient had typed it — an insurer's sheet name matches exactly, «Sí,
confirmo» is a yes — and no state is kept about what was offered.

Meta's limits (buttons: 3, title 20; list rows: 10, title 24, description 72,
id 200) are met here, so a send never fails on length.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.tenant import Sede
from app.providers.knowledge import CoverageEntry

NONE_OF_THESE = "Ninguna de estas"
CONFIRM = "Sí, confirmo"
CHANGE = "Quiero cambiar algo"

_ROW_TITLE = 24
_ROW_DESCRIPTION = 72
_REPLY = 200


@dataclass(frozen=True)
class Option:
    reply: str  # what a tap sends back as the patient's message
    title: str
    description: str | None = None


@dataclass(frozen=True)
class Choices:
    options: tuple[Option, ...]
    button: str = "Ver opciones"  # opens a list; unused for reply buttons

    def to_payload(self) -> dict:
        return {
            "button": self.button,
            "options": [
                {"reply": o.reply, "title": o.title, "description": o.description}
                for o in self.options
            ],
        }

    @classmethod
    def from_payload(cls, payload: dict | None) -> Choices | None:
        if not payload or not payload.get("options"):
            return None
        return cls(
            options=tuple(
                Option(reply=o["reply"], title=o["title"], description=o.get("description"))
                for o in payload["options"]
            ),
            button=payload.get("button") or "Ver opciones",
        )


def has_order() -> Choices:
    return Choices(
        (
            Option(reply="Tengo orden médica", title="Tengo orden"),
            Option(reply="No tengo orden médica", title="Sin orden"),
        )
    )


def sedes(all_sedes: list[Sede]) -> Choices:
    return Choices(
        tuple(Option(reply=s.name, title=_cut(s.name, _ROW_TITLE)) for s in all_sedes),
        button="Elegir sede",
    )


def confirmation() -> Choices:
    return Choices(
        (
            Option(reply=CONFIRM, title=CONFIRM),
            Option(reply=CHANGE, title=CHANGE),
        )
    )


def insurers(entries: list[CoverageEntry]) -> Choices:
    """One row per sheet entry, plus «Ninguna de estas». The title is the
    acronym when it fits, else the name, cut; the full name goes below. Of
    several names in «Sigla» (ADR 0105), the first is the acronym."""
    options: list[Option] = []
    used: set[str] = set()
    for entry in entries:
        acronym = entry.acronyms[0] if entry.acronyms else ""
        title = next(
            (
                t
                for t in (
                    acronym if acronym and len(acronym) <= _ROW_TITLE else None,
                    entry.name if len(entry.name) <= _ROW_TITLE else None,
                    _cut(acronym, _ROW_TITLE) or None,
                    _cut(entry.name, _ROW_TITLE),
                )
                if t and t not in used
            ),
            None,
        )
        if title is None:
            continue
        used.add(title)
        description = _cut(entry.name, _ROW_DESCRIPTION) if entry.name != title else None
        options.append(Option(reply=entry.name[:_REPLY], title=title, description=description))
    options.append(Option(reply=NONE_OF_THESE, title=NONE_OF_THESE))
    return Choices(tuple(options), button="Elegir obra social")


ADDRESS_OK = "Sí, es esa"
ADDRESS_WRONG = "No, es otra"


def address_confirmation() -> Choices:
    """Is the address read back the patient's? (ADR 0107)."""
    return Choices(
        options=(
            Option(reply=ADDRESS_OK, title=ADDRESS_OK),
            Option(reply=ADDRESS_WRONG, title=ADDRESS_WRONG),
        )
    )


def addresses(spellings: list[str]) -> Choices:
    """The addresses Georef found, to pick one: the street in the title, the
    rest of the spelling under it (ADR 0107)."""
    rows = []
    for spelling in spellings[:10]:
        street, _, rest = spelling.partition(",")
        rows.append(
            Option(
                reply=spelling[:_REPLY],
                title=_cut(street, _ROW_TITLE),
                description=_cut(rest, _ROW_DESCRIPTION) or None,
            )
        )
    return Choices(options=tuple(rows), button="Ver direcciones")


def slots(rows: list[tuple[str, str]]) -> Choices:
    """Free slots of a home visit as (label, title): a tap sends the label
    back, which `record_field(slot)` matches (ADR 0107)."""
    return Choices(
        options=tuple(
            Option(reply=label[:_REPLY], title=_cut(title, _ROW_TITLE)) for label, title in rows
        ),
        button="Ver turnos",
    )


def as_text(body: str, choices: Choices | None) -> str:
    """The message as the thread keeps it: the operator panel shows it and
    the model reads it back next turn. The options go last, in brackets."""
    if choices is None:
        return body
    titles = " | ".join(o.title for o in choices.options)
    return f"{body}\n\n[Opciones: {titles}]"


def fallback_text(body: str, choices: Choices) -> str:
    """What goes out as plain text if Meta refuses the interactive message."""
    lines = "\n".join(f"• {o.reply}" for o in choices.options)
    return f"{body}\n\n{lines}"


def _cut(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
