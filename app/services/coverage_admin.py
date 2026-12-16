"""Changes to a tenant's coverage list from the panel (ADR 0067).

Every change goes through `apply_change`: take the tenant's lock, check the
caller edited the current version (optimistic concurrency — the panel sends
the revision it was looking at), build the new list and save it as a
revision. `findings` is the deterministic review of a list change shared by
manual edits and imports: nothing here rewrites a cell (AGENTS.md principle 4).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CoverageRevision
from app.providers.knowledge import CoverageEntry, normalize
from app.repositories.coverage import CoverageRepository
from app.services.coverage import match_insurer
from app.services.gates import match_obrasoc

# WhatsApp rejects a text body longer than this.
WHATSAPP_TEXT_LIMIT = 4096


class InsurerNotFound(LookupError):
    """The entry to edit or delete is not on the list (any more)."""


class EmptyCoverage(ValueError):
    """A change would leave the tenant with no insurers: the bot could no
    longer answer coverage at all. Refused; an empty list is never saved."""


@dataclass(frozen=True)
class Applied:
    revision: CoverageRevision
    before: list[CoverageEntry]
    after: list[CoverageEntry]
    # Set when the removals exceed the guard: the count to confirm.
    confirm_removals_required: int | None = None


class RemovalsNeedConfirmation(Exception):
    """The change removes many insurers at once: the admin must confirm the
    exact count (each removed name becomes a "no trabajamos con…")."""

    def __init__(self, count: int):
        super().__init__(f"{count} removals need confirmation")
        self.count = count


def removals_need_confirmation(current_count: int, removed_count: int) -> bool:
    """More than 5 rows or 20% of the list at once."""
    return removed_count > max(5, current_count // 5)


class RevisionConflict(Exception):
    """The list changed since the caller loaded it."""

    def __init__(self, current: int | None):
        super().__init__(f"coverage changed; current revision is {current}")
        self.current = current


@dataclass(frozen=True)
class Finding:
    level: Literal["error", "warning"]
    code: str
    name: str
    message: str  # panel copy, Spanish


async def apply_change(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    change: Callable[[list[CoverageEntry]], list[CoverageEntry]],
    *,
    base_revision: int | None,
    source: str,
    operator_id: uuid.UUID | None,
    renamed: dict[str, str] | None = None,
    confirm_removals: int | None = None,
    enforce_removal_guard: bool = True,
) -> Applied:
    """Lock, check `base_revision` is current, save `change(current)`.

    `change` may raise to refuse (e.g. `InsurerNotFound`). Removing more rows
    than `removals_need_confirmation` allows raises `RemovalsNeedConfirmation`
    unless `confirm_removals` is exactly that count; a dry run passes
    `enforce_removal_guard=False` and reads the count off the result.
    """
    repo = CoverageRepository(session)
    await repo.lock(tenant_id)
    current_revision = await repo.current_revision_id(tenant_id)
    if current_revision != base_revision:
        raise RevisionConflict(current_revision)
    before = await repo.list_entries(tenant_id)
    after = change(list(before))
    if not after:
        raise EmptyCoverage("a coverage list cannot be empty")
    kept = {normalize(e.name) for e in after} | set((renamed or {}).values())
    removed = sum(1 for e in before if normalize(e.name) not in kept)
    required = removed if removals_need_confirmation(len(before), removed) else None
    if required is not None and enforce_removal_guard and confirm_removals != required:
        raise RemovalsNeedConfirmation(required)
    revision = await repo.save(
        tenant_id, after, source=source, operator_id=operator_id, renamed=renamed
    )
    return Applied(
        revision=revision, before=before, after=after, confirm_removals_required=required
    )


# In the lab's sheet column order.
FIELD_LABELS = {
    "mutual_code": "Código Mutual",
    "labwin_code": "Código LabWin",
    "name": "Nombre",
    "acronym": "Sigla",
    "conditions_text": "Condiciones de atención",
    "requires_authorization": "Requiere autorización",
    "order_validity_days": "Vencimiento de la orden (días)",
    "accepts_photo_order": "Acepta la orden por foto",
    "patient_notice": "Aviso al paciente",
    "order_charges": "Cargos por pedido",
}


@dataclass(frozen=True)
class FieldChange:
    name: str  # the insurer
    field: str
    before: object
    after: object


def field_changes(before: list[CoverageEntry], after: list[CoverageEntry]) -> list[FieldChange]:
    """Cell-level differences for insurers on both lists (matched by name)."""
    old = {normalize(e.name): e for e in before}
    out: list[FieldChange] = []
    for entry in after:
        previous = old.get(normalize(entry.name))
        if previous is None or previous == entry:
            continue
        for name in FIELD_LABELS:
            a, b = getattr(previous, name), getattr(entry, name)
            if a != b:
                out.append(FieldChange(entry.name, name, a, b))
    return out


def labwin_status(
    entry: CoverageEntry, obrasoc_rows: list[dict] | None, *, needs_code: bool = True
) -> str:
    """`ok` | `missing` (no code: the TXT export holds its orders, ADR 0109) |
    `not_needed` (no code, and nothing needs one) |
    `unknown_code` (not in LabWin's ObraSoc) | `unverified` (LabWin tables
    unreachable)."""
    if not entry.obrasoc_code:
        return "missing" if needs_code else "not_needed"
    if obrasoc_rows is None:
        return "unverified"
    _, status = match_obrasoc(entry, obrasoc_rows)
    return "ok" if status == "matched" else "unknown_code"


def _identity_keys(entry: CoverageEntry) -> list[str]:
    """The row's name, then each name in its «Sigla», normalized (ADR 0105)."""
    return [normalize(entry.name), *(normalize(a) for a in entry.acronyms)]


def findings(
    before: list[CoverageEntry],
    after: list[CoverageEntry],
    obrasoc_rows: list[dict] | None,
    *,
    needs_code: bool = True,
) -> list[Finding]:
    """What a reviewer should see before (or right after) a list change.

    Only what the change introduces is reported: codes and lengths of added
    or changed entries, and any name or acronym on the list whose match (the
    bot's own `match_insurer`) got worse: it identified one row and now
    several or another row, or it was free and now hits several.
    """
    old = {normalize(e.name): e for e in before}
    touched = [e for e in after if old.get(normalize(e.name)) != e]
    out: list[Finding] = []
    for entry in touched:
        status = labwin_status(entry, obrasoc_rows, needs_code=needs_code)
        if status == "missing":
            out.append(
                Finding(
                    "warning",
                    "missing_labwin_code",
                    entry.name,
                    "Sin código LabWin: las órdenes con esta obra social no salen en el archivo de LabWin hasta que lo cargues.",
                )
            )
        elif status == "unknown_code":
            out.append(
                Finding(
                    "warning",
                    "unknown_labwin_code",
                    entry.name,
                    f"El código {entry.obrasoc_code} no existe en las obras sociales de LabWin.",
                )
            )
        if len(entry.conditions_text) > WHATSAPP_TEXT_LIMIT:
            out.append(
                Finding(
                    "warning",
                    "long_conditions",
                    entry.name,
                    f"Las condiciones superan {WHATSAPP_TEXT_LIMIT} caracteres y no entran "
                    "en un mensaje de WhatsApp.",
                )
            )
    for entry in touched:
        previous = old.get(normalize(entry.name))
        before_keys = _identity_keys(previous)[1:] if previous is not None else set()
        for written in entry.acronyms:
            acronym = normalize(written)
            # Only a new or changed acronym: plan rows legitimately share one.
            if acronym in before_keys:
                continue
            owners = [
                other.name
                for other in after
                if normalize(other.name) != normalize(entry.name)
                and acronym in _identity_keys(other)
            ]
            if owners:
                out.append(
                    Finding(
                        "warning",
                        "shared_acronym",
                        entry.name,
                        f"La sigla «{written}» también identifica a {', '.join(owners)}: "
                        f"«{written}» seguido de un plan (p. ej. «{written} 210») "
                        "va a quedar ambiguo.",
                    )
                )
    if obrasoc_rows is None and touched:
        out.append(
            Finding(
                "warning",
                "labwin_unverified",
                "",
                "No se pudo consultar LabWin: los códigos no se verificaron.",
            )
        )

    after_keys = {normalize(e.name) for e in after}
    queries = {q for e in after for q in (e.name, *e.acronyms) if q}
    for query in sorted(queries, key=normalize):
        was = match_insurer(before, query)
        was_entry = was.entry if was is not None else None
        if was_entry is not None and normalize(was_entry.name) not in after_keys:
            continue  # its row was removed; the diff already says so
        now = match_insurer(after, query)
        now_entry = now.entry if now is not None else None
        if was_entry is not None and now_entry is None:
            out.append(
                Finding(
                    "warning",
                    "ambiguous",
                    was_entry.name,
                    f"«{query}» ya no identifica solo a {was_entry.name}: "
                    "el bot va a pedir que el paciente especifique.",
                )
            )
        elif (
            was_entry is not None
            and normalize(now_entry.name) != normalize(was_entry.name)
            and normalize(query) not in _identity_keys(now_entry)
        ):
            out.append(
                Finding(
                    "warning",
                    "ambiguous",
                    now_entry.name,
                    f"«{query}» ahora identifica a {now_entry.name} en vez de {was_entry.name}.",
                )
            )
        elif was is None and now is not None and now_entry is None:
            names = ", ".join(e.name for e in now.candidates)
            out.append(
                Finding(
                    "warning",
                    "ambiguous",
                    now.candidates[0].name,
                    f"«{query}» coincide con varias obras sociales ({names}): "
                    "el bot va a pedir que el paciente especifique.",
                )
            )
    return out
