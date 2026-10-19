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
import html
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
from app.services.gates import alias_key, check_practices, resolve_nomen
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


def load_aliases(path: Path, nomen: list[dict]) -> dict[str, tuple[str, ...]]:
    """The synonyms CSV as `practice_aliases` holds it once seeded: rows the
    seed would reject are left out, as they would be missing in staging."""
    catalog = {row["Abrev"]: row["Nombre"] for row in nomen}
    plan = plan_aliases(read_csv(path.read_bytes()), catalog, {})
    for problem in plan.problems:
        print(f"aliases: {problem}", file=sys.stderr)
    return {alias_key(written): tuple(a for a, _ in rows) for written, rows in plan.rows}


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
) -> None:
    extraction = order.extraction
    if extraction is None:
        return
    # As `DeskEngine._read_order`: blank lines dropped; no order or no study
    # read is a retake, before any gate.
    practices = [p for p in extraction.practices if (p.name or "").strip()]
    if not extraction.is_medical_order or not practices:
        order.retake = True
        return
    checked = check_practices(practices, nomen, aliases)
    order.critical = checked.critical
    how = {p.name: resolve_nomen(p.name, p.abbreviation, nomen, aliases).how for p in practices}
    order.lines = [dict(line, how=how.get(line["as_written"], "")) for line in checked.practices]
    for line in order.lines:
        if line["status"] == "matched" and line["how"] == "ambiguous":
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

STYLE = """
:root{--bg:#fff;--fg:#1c1c1c;--muted:#666;--line:#ddd;--ok:#1b7f3b;--warn:#a15c00;--bad:#b3261e;--chip:#f2f2f2}
@media (prefers-color-scheme:dark){:root{--bg:#161616;--fg:#e8e8e8;--muted:#9a9a9a;--line:#333;--ok:#5cc47e;--warn:#e0a24a;--bad:#ef6b62;--chip:#262626}}
body{background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,sans-serif;margin:0 auto;max-width:1200px;padding:16px}
h1{font-size:20px}h2{font-size:16px;margin:0 0 8px}
.note{color:var(--muted)}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.stat{background:var(--chip);border-radius:6px;padding:8px 12px}
.stat b{display:block;font-size:18px}
.order{border:1px solid var(--line);border-radius:8px;display:grid;gap:16px;grid-template-columns:minmax(0,320px) minmax(0,1fr);margin:16px 0;padding:12px}
@media (max-width:700px){.order{grid-template-columns:minmax(0,1fr)}}
.order img{border:1px solid var(--line);max-width:100%}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}
.fields td:first-child{color:var(--muted);white-space:nowrap;width:1%}
.cands{color:var(--muted);font-size:12px}
body.only-derive .order:not(.derive){display:none}
"""

LINE_CLASS = {"matched": "ok", "skipped": "", "ambiguous": "warn", "unknown": "bad"}
# What «Elegí la práctica» leaves to the operator for a pending line.
OPERATOR_TASK = {
    "ambiguous": "Operador elige entre {n} opciones",
    "unknown": "Operador busca en el nomenclador",
}


def _operator_orders(orders: list[Order], status: str) -> int:
    return sum(1 for o in orders if any(line["status"] == status for line in o.lines))


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value))


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "—"


def render(orders: list[Order], out: Path, usage: Counter, coverage_used: bool) -> str:
    read = [o for o in orders if o.extraction is not None]
    retakes = [o for o in read if o.retake]
    medical = [o for o in read if not o.retake]
    clean = [o for o in medical if not o.critical]
    # One per line written on the order: a study remembered as several
    # practices (UROCULTIVO → RDC + TIP + ATB) counts once.
    lines = [
        line
        for o in medical
        for line in {line["as_written"]: line for line in reversed(o.lines)}.values()
    ]
    by_how = Counter(
        line["how"] if line["status"] == "matched" else line["status"] for line in lines
    )
    insurer = Counter(o.insurer for o in medical)
    unresolved = Counter(
        line["as_written"].strip() for line in lines if line["status"] in ("unknown", "ambiguous")
    )
    unread = sum(o.extraction.unread_practice_count for o in medical)

    stats = [
        ("Archivos", len(orders)),
        ("Leídos", len(read)),
        ("Pide otra foto", len(retakes)),
        ("Órdenes con estudios", len(medical)),
        ("Sin derivar", f"{len(clean)} ({_pct(len(clean), len(medical))})"),
        ("Operador elige de una lista", _operator_orders(medical, "ambiguous")),
        ("Operador busca en el nomenclador", _operator_orders(medical, "unknown")),
        ("Renglones", len(lines)),
        ("Renglones sin leer", unread),
        ("DNI leído", sum(1 for o in medical if o.dni)),
        (
            "Llamadas / tokens",
            f"{usage['calls']} / {usage['input']:,} in · {usage['output']:,} out",
        ),
    ]
    parts = [
        "<!doctype html><html lang='es'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>Lectura de órdenes</title><style>{STYLE}</style></head><body>",
        "<h1>Lectura de órdenes</h1>",
        "<p class='note'>Mismo camino que una foto por WhatsApp: visión → prácticas contra el "
        "nomenclador y los sinónimos de <code>data/</code> → obra social estricta. El veredicto es el "
        "de staging (las compuertas bloquean); producción hoy solo lo reporta. Las imágenes "
        "del portal pueden ser más limpias que las fotos de un paciente.</p>",
        "<div class='stats'>",
        *(f"<div class='stat'>{_e(k)}<b>{_e(v)}</b></div>" for k, v in stats),
        "</div>",
        "<h2>Renglones por resultado</h2><table><tr><th>Resultado</th><th>Renglones</th></tr>",
        *(f"<tr><td>{_e(k)}</td><td>{v}</td></tr>" for k, v in by_how.most_common()),
        "</table><br>",
        "<h2>Obra social</h2><table><tr><th>Resultado</th><th>Órdenes</th></tr>",
        *(f"<tr><td>{_e(k)}</td><td>{v}</td></tr>" for k, v in insurer.most_common()),
        "</table>",
    ]
    if not coverage_used:
        parts.append(
            "<p class='note'>Sin <code>--coverage</code>: la obra social no se chequeó.</p>"
        )
    parts += [
        "<br><h2>Textos que van a una persona (unknown / ambiguous)</h2>",
        "<p class='note'>También en <code>unresolved_aliases.csv</code>, listo para completar "
        "las abreviaturas.</p><table><tr><th>Escrito</th><th>Veces</th></tr>",
        *(f"<tr><td>{_e(k)}</td><td>{v}</td></tr>" for k, v in unresolved.most_common()),
        "</table>",
        "<p><label><input type='checkbox' "
        "onchange=\"document.body.classList.toggle('only-derive',this.checked)\"> "
        "Solo las que derivan</label></p>",
    ]
    for o in orders:
        parts.append(_render_order(o, out))
    parts.append("</body></html>")
    return "\n".join(parts)


def _render_order(o: Order, out: Path) -> str:
    href = _e(os.path.relpath(o.path, out))
    if o.path.suffix.lower() == ".pdf":
        preview = f"<a href='{href}' target='_blank'>Abrir PDF</a>"
    else:
        preview = f"<a href='{href}' target='_blank'><img src='{href}' loading='lazy'></a>"
    x = o.extraction
    derive = x is None or o.retake or o.critical
    if o.error:
        verdict = f"<span class='bad'>{_e(o.error)}</span>"
    elif not x.is_medical_order:
        verdict = "<span class='bad'>No es una orden: pide otra foto</span>"
    elif o.retake:
        verdict = "<span class='bad'>No se leyó ningún estudio: pide otra foto</span>"
    elif o.critical:
        verdict = "<span class='bad'>Deriva: hay estudios que revisa una persona</span>"
    else:
        verdict = "<span class='ok'>Sigue sola</span>"
    body = [f"<h2>{_e(o.path.name)}</h2><p>{verdict}</p>"]
    if x is not None and x.is_medical_order:
        insurer = _e(x.insurer_name)
        if o.insurer_entry:
            insurer += f" → {_e(o.insurer_entry)}"
        insurer += f" <span class='cands'>({_e(o.insurer)})</span>"
        fields = [
            ("Paciente", _e(x.patient_full_name)),
            (
                "Documento",
                f"{_e(x.document_type)} {_e(x.document_number)}"
                + (
                    ""
                    if o.dni or not x.document_number
                    else " <span class='warn'>(no pasa como DNI)</span>"
                ),
            ),
            ("Nacimiento", _e(x.birth_date)),
            ("Obra social", insurer),
            ("Credencial", _e(x.credential_number)),
            ("Médico", _e(x.doctor_name)),
            ("Fecha", _e(x.order_date)),
            ("Sin leer", f"{x.unread_practice_count} renglón(es)"),
            ("Ilegible", _e(", ".join(x.illegible_fields))),
        ]
        body.append("<table class='fields'>")
        body += [f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in fields]
        body.append("</table><br><table><tr><th>Escrito</th><th>Resultado</th><th>LabWin</th></tr>")
        for line in o.lines:
            written = _e(line["as_written"])
            labwin = (
                f"{_e(line['abbreviation'])} · {_e(line['name'])}"
                if line["status"] == "matched"
                else ""
            )
            if line.get("candidates"):
                labwin = (
                    "<div class='cands'>"
                    + "<br>".join(
                        f"{_e(c['abbreviation'])} · {_e(c['name'])}" for c in line["candidates"]
                    )
                    + "</div>"
                )
            if line["status"] in OPERATOR_TASK:
                n = len(line.get("candidates") or [])
                result = OPERATOR_TASK[line["status"]].format(n=n)
                if n == 1:
                    result = "Operador confirma la única opción"
            elif line["status"] == "matched":
                result = f"matched ({line['how']})"
            else:
                result = line["status"]
            cls = LINE_CLASS.get(line["status"], "")
            body.append(
                f"<tr><td>{written}</td><td class='{cls}'>{_e(result)}</td><td>{labwin}</td></tr>"
            )
        body.append("</table>")
    klass = "order derive" if derive else "order"
    return f"<section class='{klass}'><div>{preview}</div><div>{''.join(body)}</div></section>"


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

    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in MEDIA_TYPES and p.is_file())
    if args.limit:
        files = files[: args.limit]
    if not files:
        print(f"no orders in {folder}", file=sys.stderr)
        return 1

    nomen = load_nomen(args.nomen)
    aliases = load_aliases(args.aliases, nomen)
    coverage = load_coverage(args.coverage)
    print(
        f"{len(files)} archivos · Nomen {len(nomen)} · sinónimos {len(aliases)} · "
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
        score(o, nomen, aliases, coverage)

    usage = client.usage if client else Counter()
    (out / "report.html").write_text(
        render(orders, out, usage, coverage is not None), encoding="utf-8"
    )
    write_unresolved(orders, out / "unresolved_aliases.csv")
    medical = [o for o in orders if o.extraction and not o.retake]
    print(
        f"{len(medical)} órdenes · {sum(not o.critical for o in medical)} sin derivar · "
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
