"""The laboratory's preparation texts as the bot reads them (ADR 0108)."""

from collections.abc import Iterable
from dataclasses import dataclass, field

from app.providers.knowledge import normalize


@dataclass(frozen=True)
class Preparation:
    title: str
    # Quoted as the laboratory wrote it (principle 4).
    body: str


def preparations_for(
    abbreviations: Iterable[str | None], by_practice: dict[str, Preparation]
) -> list[Preparation]:
    """The preparations of an order's practices, in the order's order, each
    once even when several of its practices share it (PSA and PSA libre)."""
    found: list[Preparation] = []
    for abbreviation in abbreviations:
        preparation = by_practice.get((abbreviation or "").strip())
        if preparation is not None and preparation not in found:
            found.append(preparation)
    return found


@dataclass
class Plan:
    """What a file would do: the rows to write, and why it cannot if not."""

    # (title, body, [abrev]) in file order; [abrev] empty = pending.
    rows: list[tuple[str, str, list[str]]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    # The titles still without practices, also in `rows`.
    pending: list[str] = field(default_factory=list)


def plan_preparations(items: list[dict], catalog: set[str]) -> Plan:
    """Check the file's preparations against the laboratory's catalog abbreviations."""
    plan = Plan()
    titles: dict[str, str] = {}
    owners: dict[str, str] = {}
    for item in items:
        title = str(item.get("title") or "").strip()
        body = str(item.get("body") or "").strip()
        abrevs = list(
            dict.fromkeys(str(a).strip() for a in item.get("abrevs") or [] if str(a).strip())
        )
        if not title or not body:
            plan.problems.append(f"«{title or body[:30]}»: falta el título o el texto")
            continue
        key = normalize(title)
        if key in titles:
            plan.problems.append(f"«{title}» y «{titles[key]}» son la misma preparación")
            continue
        titles[key] = title
        missing = [a for a in abrevs if a not in catalog]
        if missing:
            plan.problems.append(f"«{title}»: {', '.join(missing)} no está en el catálogo")
            continue
        taken = [a for a in abrevs if a in owners]
        if taken:
            plan.problems.append(
                "; ".join(f"«{title}»: {a} ya está en «{owners[a]}»" for a in taken)
            )
            continue
        owners.update((a, title) for a in abrevs)
        if not abrevs:
            plan.pending.append(title)
        plan.rows.append((title, body, abrevs))
    return plan
