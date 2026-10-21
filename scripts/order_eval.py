"""Read a folder of real order photos/PDFs the way the bot does and write a
local HTML report to review the reading in bulk (roadmap «Study synonyms»).

    uv run python -m scripts.order_eval --orders ~/ordenes [--coverage coverage.json]
    uv run python -m scripts.order_eval --orders ~/ordenes --limit 10     # pilot
    uv run python -m scripts.order_eval --orders ~/ordenes --dry          # no model calls

Each file goes through the photo path of production, nothing reimplemented:
`preprocess_image` → `LLMProvider.extract_order` (the vision model and
effort of settings) → `check_practices` against the LabWin catalog export
and the laboratory's synonyms in `data/` (what staging matches against) →
the strict `match_insurer` the photo uses, after the private-pay words.
The verdict follows `DeskEngine._read_order` as staging runs it (gates
blocking): no order or no study read asks for another photo; otherwise
«Deriva» is `check_practices(...).critical`, the condition on which the desk
hands an order off as soon as it is read. Production only reports it today.

Vision is the only paid step and is cached per file content in
`<out>/cache/`: re-running after the synonyms change re-scores every order
for free; `--refresh` reads them again. `--dry` never calls the model and
reports only what is cached. The run prints the tokens used.

The orders are real patient data: the report, the cache and the CSV of
unresolved texts stay in `--out` (default `<orders>/_eval`, outside the
repo), Langfuse is never configured here, and the console masks digits.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

from app.config import get_settings
from app.domain.order import OrderExtraction
from app.providers.knowledge import CoverageEntry, normalize
from app.providers.llm import PDF_MEDIA_TYPE, LLMError, LLMProvider
from app.services.coverage import match_insurer
from app.services.coverage_import import read_csv
from app.services.desk.engine import PRIVATE_PAY_ON_ORDER
from app.services.extraction import preprocess_image
from app.services.gates import ContextAliases, alias_key, check_practices, resolve_nomen
from app.services.practice_catalog import as_nomen_row, parse_practice_rows
from app.services.validators import validate_dni

from .seed_practice_aliases import DEFAULT_FILE as ALIASES_FILE
from .seed_practice_aliases import plan_aliases
from .seed_practices import DEFAULT_FILE as NOMEN_FILE

MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": PDF_MEDIA_TYPE,
}


def mask(text: str) -> str:
    return re.sub(r"\d", "#", text)


# --- tables -----------------------------------------------------------------


def load_nomen(path: Path) -> list[dict]:
    parsed = parse_practice_rows(read_csv(path.read_bytes()))
    return [as_nomen_row(entry) for entry in parsed.entries]


def load_aliases(
    path: Path, nomen: list[dict]
) -> tuple[dict[str, tuple[str, ...]], ContextAliases]:
    """The synonyms CSV as `practice_aliases` holds it once seeded — the
    plain studies and the conditional ones (ADR 0091) — with the rows the
    seed would reject left out, as they would be missing in staging."""
    catalog = {row["Abrev"]: row["Nombre"] for row in nomen}
    plan = plan_aliases(read_csv(path.read_bytes()), catalog, {})
    for problem in plan.problems:
        print(f"aliases: {problem}", file=sys.stderr)
    plain = {
        alias_key(written): tuple(a for a, _ in rows)
        for written, rows, requires in plan.rows
        if not requires
    }
    context = {
        alias_key(written): (tuple(a for a, _ in rows), frozenset(requires))
        for written, rows, requires in plan.rows
        if requires
    }
    return plain, context


def load_coverage(path: Path | None) -> list[CoverageEntry] | None:
    if path is None:
        return None
    raw = json.loads(path.read_text())
    return [CoverageEntry(**row) for row in raw]


# --- vision -----------------------------------------------------------------


class _MeteredMessages:
    def __init__(self, inner, usage: Counter) -> None:
        self._inner = inner
        self._usage = usage

    async def create(self, **kwargs):
        response = await self._inner.create(**kwargs)
        u = response.usage
        self._usage["calls"] += 1
        self._usage["input"] += u.input_tokens
        self._usage["output"] += u.output_tokens
        return response


class MeteredClient:
    """The Anthropic client, counting the tokens of every call."""

    def __init__(self, inner: anthropic.AsyncAnthropic) -> None:
        self.usage: Counter = Counter()
        self.messages = _MeteredMessages(inner.messages, self.usage)


def build_provider(client: MeteredClient) -> LLMProvider:
    """As `app/main.py` builds it, without Langfuse (patient data)."""
    settings = get_settings()
    return LLMProvider(
        api_key=settings.anthropic_api_key,
        model=settings.llm_model,
        max_tokens=settings.llm_max_tokens,
        timeout_seconds=settings.llm_timeout_seconds,
        effort=settings.llm_effort or None,
        vision_model=settings.vision_model,
        vision_effort=settings.vision_effort or None,
        vision_max_tokens=settings.vision_max_tokens,
        vision_timeout_seconds=settings.vision_timeout_seconds,
        client=client,  # type: ignore[arg-type] — only `messages.create` is used
        langfuse=None,
    )


@dataclass
class Order:
    path: Path
    digest: str
    extraction: OrderExtraction | None = None
    error: str | None = None
    lines: list[dict] = field(default_factory=list)
    retake: bool = False  # the bot asks for another photo
    unreadable: bool = False  # study lines seen, none read: a person reads them
    critical: bool = False
    insurer: str = ""  # matched | particular | ambiguous | not_in_sheet | none | unchecked
    insurer_entry: str = ""
    dni: str | None = None


async def read_order(
    order: Order, provider: LLMProvider | None, cache: Path, refresh: bool, sem: asyncio.Semaphore
) -> None:
    cached = cache / f"{order.digest}.json"
    if cached.exists() and not refresh:
        order.extraction = OrderExtraction.model_validate_json(cached.read_text())
        return
    if provider is None:
        order.error = "sin leer (--dry)"
        return
    data = order.path.read_bytes()
    vision_bytes, vision_type = preprocess_image(data, MEDIA_TYPES[order.path.suffix.lower()])
    async with sem:
        try:
            order.extraction = await provider.extract_order(vision_bytes, vision_type)
        except LLMError as exc:
            order.error = f"la visión falló: {exc}"
            print(f"{order.path.name}: {mask(order.error)}", file=sys.stderr)
            return
    cached.write_text(order.extraction.model_dump_json(indent=2))
    print(f"leída {order.path.name}", file=sys.stderr)


# --- scoring ----------------------------------------------------------------


def score(
    order: Order,
    nomen: list[dict],
    aliases: dict[str, tuple[str, ...]],
    coverage: list[CoverageEntry] | None,
    context: ContextAliases | None = None,
) -> None:
    extraction = order.extraction
    if extraction is None:
        return
    # As `DeskEngine._read_order`: blank lines dropped; study lines seen but
    # none read hand off, no order or no line is a retake, before any gate.
    practices = [p for p in extraction.practices if (p.name or "").strip()]
    if extraction.is_medical_order and not practices and extraction.unread_practice_count:
        order.unreadable = True
        return
    if not extraction.is_medical_order or not practices:
        order.retake = True
        return
    checked = check_practices(practices, nomen, aliases, context)
    order.critical = checked.critical
    how = {p.name: resolve_nomen(p.name, p.abbreviation, nomen, aliases).how for p in practices}
    order.lines = [dict(line, how=how.get(line["as_written"], "")) for line in checked.practices]
    for line in order.lines:
        if line["status"] == "matched" and alias_key(line["as_written"]) in (context or {}):
            line["how"] = "context"  # a conditional synonym the order satisfied
        elif line["status"] == "matched" and line["how"] == "ambiguous":
            line["how"] = "covered_by"  # the request already holds one candidate
    order.dni = validate_dni(candidate=extraction.document_number or "")

    insurer = (extraction.insurer_name or "").strip()
    if normalize(insurer) in PRIVATE_PAY_ON_ORDER:
        order.insurer = "particular"
    elif not insurer:
        order.insurer = "none"
    elif coverage is None:
        order.insurer = "unchecked"
    else:
        match = match_insurer(coverage, insurer)
        if match is None:
            order.insurer = "not_in_sheet"
        elif match.entry is not None:
            order.insurer, order.insurer_entry = "matched", match.entry.name
        else:
            order.insurer = "ambiguous"
            order.insurer_entry = " / ".join(e.name for e in match.candidates)


# --- report -----------------------------------------------------------------

TEMPLATE = Path(__file__).with_name("order_eval_report.html")

HOW_LABELS = {
    "alias": "Sinónimo",
    "abbreviation": "Abreviatura impresa",
    "name": "Nombre exacto",
    "spelling": "Misma ortografía",
    "word_order": "Mismas palabras en otro orden",
    "contained": "Solo difieren calificadores",
    "covered_by": "Por el resto de la orden",
    "context": "Sinónimo según el resto de la orden",
}
RESULT_LABELS = {
    "confirm": "Operador confirma la única opción",
    "pick": "Operador elige de una lista",
    "search": "Operador busca en el nomenclador",
    "skipped": "Administrativo: se omite",
}
INSURER_LABELS = {
    "matched": "En la planilla",
    "particular": "Particular",
    "ambiguous": "Varias filas de la planilla",
    "not_in_sheet": "No está en la planilla: se le pregunta",
    "none": "La orden no la trae",
    "unchecked": "Sin chequear",
}


def _verdict(o: Order) -> str:
    if o.extraction is None:
        return "error"
    if o.retake:
        return "retake"
    if o.unreadable:
        return "unreadable"
    statuses = {line["status"] for line in o.lines}
    if "unknown" in statuses:
        return "search"
    if "ambiguous" in statuses:
        return "pick"
    return "handoff" if o.critical else "ok"


def _groups(o: Order) -> list[dict]:
    """One per line written on the order, with every practice it became."""
    groups: dict[str, dict] = {}
    for line in o.lines:
        written = line["as_written"]
        group = groups.get(written)
        if group is None:
            candidates = [[c["abbreviation"], c["name"]] for c in line.get("candidates") or []]
            if line["status"] == "matched":
                result, label = "resolved", HOW_LABELS.get(line["how"], line["how"])
            elif line["status"] == "skipped":
                result, label = "skipped", RESULT_LABELS["skipped"]
            elif line["status"] == "unknown":
                result, label = "search", RESULT_LABELS["search"]
            elif len(candidates) == 1:
                result, label = "confirm", RESULT_LABELS["confirm"]
            else:
                result, label = "pick", f"Operador elige entre {len(candidates)} opciones"
            group = groups[written] = {
                "key": alias_key(written) or written,
                "written": written.strip(),
                "abbreviation": None if line["status"] == "matched" else line.get("abbreviation"),
                "result": result,
                "how": line["how"],
                "label": label,
                "practices": [],
                "candidates": candidates,
            }
        if line["status"] == "matched":
            group["practices"].append([line["abbreviation"], line["name"]])
    return list(groups.values())


def _order_data(o: Order, out: Path) -> dict:
    x = o.extraction
    fields: list[list[str | None]] = []
    if x is not None:
        insurer = x.insurer_name or ""
        if o.insurer_entry:
            insurer += f" → {o.insurer_entry}"
        fields = [
            ["Paciente", x.patient_full_name, None],
            [
                "Documento",
                " ".join(filter(None, [x.document_type, x.document_number])),
                None if o.dni or not x.document_number else "no pasa como DNI",
            ],
            ["Nacimiento", x.birth_date, None],
            ["Obra social", insurer, INSURER_LABELS.get(o.insurer) if x.insurer_name else None],
            ["Credencial", x.credential_number, None],
            ["Médico", x.doctor_name, None],
            ["Fecha", x.order_date, None],
            ["Ilegible", ", ".join(x.illegible_fields), None],
        ]
    reason = None
    if x is not None and not x.is_medical_order:
        reason = "La visión dice que no es una orden médica."
    elif o.unreadable:
        reason = (
            f"Vio {x.unread_practice_count} renglón(es) de estudios y no leyó ninguno con certeza: "
            "deriva sin pedir otra foto."
        )
    elif o.retake:
        reason = "Es una orden, pero no se ve ningún renglón de estudios."
    return {
        "file": o.path.name,
        "title": re.sub(r"[0-9a-f]{16,}", "…", o.path.stem),
        "href": os.path.relpath(o.path, out),
        "pdf": o.path.suffix.lower() == ".pdf",
        "verdict": _verdict(o),
        "error": o.error,
        "reason": reason,
        "patient": x.patient_full_name if x else None,
        "dni": bool(o.dni),
        "fields": fields,
        "unread": x.unread_practice_count if x else 0,
        "insurer": {"status": o.insurer or "none", "entry": o.insurer_entry},
        "groups": _groups(o),
    }


def render(
    orders: list[Order], out: Path, usage: Counter, *, coverage_used: bool, nomen: int, aliases: int
) -> str:
    """The report page: the template with the run as JSON (rendered in the
    browser; no dependencies, works offline)."""
    run = {
        "orders": [_order_data(o, out) for o in orders],
        "nomen": nomen,
        "aliases": aliases,
        "coverage_used": coverage_used,
        "usage": {k: usage[k] for k in ("calls", "input", "output")},
        "how_labels": HOW_LABELS,
        "result_labels": RESULT_LABELS,
        "insurer_labels": INSURER_LABELS,
    }
    payload = json.dumps(run, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/null", payload)


def write_unresolved(orders: list[Order], path: Path) -> None:
    seen: dict[str, str] = {}
    for o in orders:
        for line in o.lines:
            if line["status"] in ("unknown", "ambiguous"):
                seen.setdefault(alias_key(line["as_written"]), line["as_written"].strip())
    rows = ["escrito;abrevs"] + [f"{written.replace(';', ',')};" for written in seen.values()]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


# --- main -------------------------------------------------------------------


async def main(args: argparse.Namespace) -> int:
    folder = args.orders.expanduser().resolve()
    out = (args.out or folder / "_eval").expanduser().resolve()
    cache = out / "cache"
    cache.mkdir(parents=True, exist_ok=True)

    files = sorted(
        (p for p in folder.iterdir() if p.suffix.lower() in MEDIA_TYPES and p.is_file()),
        key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)],
    )
    if args.limit:
        files = files[: args.limit]
    if not files:
        print(f"no orders in {folder}", file=sys.stderr)
        return 1

    nomen = load_nomen(args.nomen)
    aliases, context = load_aliases(args.aliases, nomen)
    coverage = load_coverage(args.coverage)
    print(
        f"{len(files)} archivos · Nomen {len(nomen)} · sinónimos {len(aliases) + len(context)} · "
        f"coberturas {len(coverage) if coverage is not None else '—'}",
        file=sys.stderr,
    )

    client = None
    provider = None
    settings = get_settings()
    if settings.langfuse_public_key or settings.langfuse_secret_key:
        # The parsed orders (names, DNI) would be traced if anything set it up.
        print("blank LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY first", file=sys.stderr)
        return 1
    if not args.dry:
        if not get_settings().anthropic_api_key:
            print("ANTHROPIC_API_KEY is not set (or use --dry)", file=sys.stderr)
            return 1
        client = MeteredClient(
            anthropic.AsyncAnthropic(
                api_key=get_settings().anthropic_api_key,
                timeout=get_settings().vision_timeout_seconds,
            )
        )
        provider = build_provider(client)

    orders = [Order(p, hashlib.sha256(p.read_bytes()).hexdigest()) for p in files]
    sem = asyncio.Semaphore(args.concurrency)
    await asyncio.gather(*(read_order(o, provider, cache, args.refresh, sem) for o in orders))
    for o in orders:
        score(o, nomen, aliases, coverage, context)

    # Vision usage over every run into this folder: a --dry re-score keeps it.
    usage_file = out / "usage.json"
    usage = Counter(json.loads(usage_file.read_text())) if usage_file.exists() else Counter()
    usage.update(client.usage if client else Counter())
    usage_file.write_text(json.dumps(dict(usage)))
    (out / "report.html").write_text(
        render(
            orders,
            out,
            usage,
            coverage_used=coverage is not None,
            nomen=len(nomen),
            aliases=len(aliases) + len(context),
        ),
        encoding="utf-8",
    )
    write_unresolved(orders, out / "unresolved_aliases.csv")
    medical = [o for o in orders if o.extraction and not o.retake]
    print(
        f"{len(medical)} órdenes · {sum(not o.critical for o in medical if not o.unreadable)} "
        "sin derivar · "
        f"visión: {usage['calls']} llamadas, {usage['input']:,} tokens in, "
        f"{usage['output']:,} out",
        file=sys.stderr,
    )
    print(out / "report.html")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--orders", type=Path, required=True, help="folder with the orders")
    parser.add_argument("--out", type=Path, help="report folder (default <orders>/_eval)")
    parser.add_argument("--coverage", type=Path, help="coverage_entries snapshot (JSON list)")
    parser.add_argument("--nomen", type=Path, default=NOMEN_FILE)
    parser.add_argument("--aliases", type=Path, default=ALIASES_FILE)
    parser.add_argument("--limit", type=int, default=0, help="first N files only (pilot)")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--refresh", action="store_true", help="read cached files again")
    parser.add_argument("--dry", action="store_true", help="no model calls: cached reads only")
    sys.exit(asyncio.run(main(parser.parse_args())))
