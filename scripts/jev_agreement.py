"""Aggregate Jev shadow agreement vs `turn.proposal` (ADR 0035 / ADR 0038).

Reads structlog JSON lines (`jev.shadow`) from stdin or a file and prints:
n, agreement rate vs `turn_intent`, confusion by label, low-confidence
buckets. Digit runs are redacted in the printed output.

Jev Choice is the message-kind catalog (ADR 0038). Haiku `TurnIntent` may
still emit increment-0 names (`faq_hours`, `estudio_sin_orden`, …). Agreement
canonicalizes both sides onto Choice before comparing — `estudio_sin_orden`
maps to `estudio_request` (the "no order" half is the `has_order` slot, not a
kind of message; ADR 0041 dropped the Noul). Logged `agrees` is ignored; this script recomputes.

Jev stays in shadow: this script never changes a reply or a state. Promotion
to a guard (code slot `has_order=false` on inviting a photo, first) is a later
ticket that needs Mariano's explicit go *and* live numbers.

Examples:

    python -m scripts.jev_agreement < jev-shadow.jsonl
    python -m scripts.jev_agreement --file /tmp/jev-shadow.jsonl

    # From a laptop with Railway CLI, last 7 days of the API service:
    railway logs --service labo-agent --since 7d --raw \\
      | python -m scripts.jev_agreement
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any, TextIO

from app.providers.typesafe import canonical_jev_choice, choices_agree

# Current Jev Choice catalog (ADR 0038). Confusion rows/cols use these after
# both sides are canonicalized; raw Haiku / increment-0 names still appear
# in the count lines.
_LABELS = (
    "horarios_request",
    "cobertura_request",
    "prep_request",
    "orden_request",
    "estudio_request",
    "fill_slot",
    "confirm",
    "human",
    "out_of_scope",
    "other",
)

_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")
_EVENT_NAME = "jev.shadow"

# Confidence is a concentration measure, not correctness (TypeSafe guidance).
# Buckets exist so a later promotion ticket can see whether disagreements
# cluster at the low end.
_CONFIDENCE_BUCKETS = (
    ("<0.50", 0.0, 0.50),
    ("0.50–0.80", 0.50, 0.80),
    (">=0.80", 0.80, 1.01),
)


def redact_digits(value: Any) -> Any:
    """Replace digit runs. Walks strings, dicts and lists so a DNI in a
    leftover field cannot reach stdout."""
    if isinstance(value, str):
        return _DIGIT_RUN_RE.sub("[num]", value)
    if isinstance(value, dict):
        return {str(key): redact_digits(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_digits(item) for item in value]
    return value


def _first_json_object(line: str) -> str | None:
    """Railway and docker often prefix JSON with a timestamp. Take from the
    first '{'."""
    stripped = line.strip()
    if not stripped:
        return None
    start = stripped.find("{")
    if start < 0:
        return None
    return stripped[start:]


def _unwrap(record: dict) -> dict:
    """Accept the structlog line, or a one-level wrapper (`log`, `payload`,
    `record`, `json`) used by some log drains."""
    for key in ("log", "payload", "record", "json"):
        inner = record.get(key)
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except json.JSONDecodeError:
                inner = None
        if isinstance(inner, dict) and _event_name(inner) == _EVENT_NAME:
            return inner
        if isinstance(inner, dict) and _event_name(record) != _EVENT_NAME:
            # Wrapper without its own event name; keep unwrapping once.
            if _event_name(inner):
                return inner
    return record


def _event_name(record: dict) -> str | None:
    for key in ("message", "event", "msg"):
        value = record.get(key)
        if isinstance(value, str):
            return value
    return None


def parse_line(line: str) -> dict | None:
    blob = _first_json_object(line)
    if blob is None:
        return None
    try:
        record = json.loads(blob)
    except json.JSONDecodeError:
        return None
    if not isinstance(record, dict):
        return None
    record = _unwrap(record)
    if _event_name(record) != _EVENT_NAME:
        return None
    return record


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def _confidence_bucket(confidence: float | None) -> str:
    if confidence is None:
        return "unknown"
    for label, lo, hi in _CONFIDENCE_BUCKETS:
        if lo <= confidence < hi:
            return label
    return "unknown"


def summarize(records: Iterable[dict]) -> dict:
    n = 0
    compared = 0
    agrees = 0
    uncompared = 0
    confusion: Counter[tuple[str, str]] = Counter()
    jev_labels: Counter[str] = Counter()
    turn_labels: Counter[str] = Counter()
    buckets: dict[str, list[int]] = {label: [0, 0, 0] for label, _lo, _hi in _CONFIDENCE_BUCKETS}
    buckets["unknown"] = [0, 0, 0]  # n, compared, agrees

    for record in records:
        n += 1
        jev_choice = record.get("jev_choice")
        turn_intent = record.get("turn_intent")
        jev = jev_choice if isinstance(jev_choice, str) else None
        turn = turn_intent if isinstance(turn_intent, str) else None
        if jev:
            jev_labels[jev] += 1
        if turn:
            turn_labels[turn] += 1

        # Recompute on canonical labels. Logged `agrees` may be from the
        # increment-0 same-string comparison and would be a false negative
        # after the catalog split (ADR 0038).
        compared_this = False
        agreement = None
        if jev is None or turn is None:
            uncompared += 1
        else:
            compared_this = True
            compared += 1
            agreement = choices_agree(jev, turn)
            if agreement:
                agrees += 1
            confusion[(canonical_jev_choice(turn), canonical_jev_choice(jev))] += 1

        bucket = _confidence_bucket(_as_float(record.get("jev_confidence")))
        stats = buckets.setdefault(bucket, [0, 0, 0])
        stats[0] += 1
        if compared_this:
            stats[1] += 1
            if agreement:
                stats[2] += 1

    rate = (agrees / compared) if compared else None
    return {
        "n": n,
        "compared": compared,
        "agrees": agrees,
        "uncompared": uncompared,
        "agreement_rate": rate,
        "confusion": confusion,
        "jev_labels": jev_labels,
        "turn_labels": turn_labels,
        "buckets": buckets,
    }


def _labels_in_use(summary: dict) -> list[str]:
    seen: set[str] = set(_LABELS)
    seen.update(canonical_jev_choice(label) for label in summary["jev_labels"])
    seen.update(canonical_jev_choice(label) for label in summary["turn_labels"])
    extra = sorted(label for label in seen if label not in _LABELS)
    return list(_LABELS) + extra


def format_report(summary: dict) -> str:
    lines: list[str] = []
    lines.append("Jev shadow agreement (vs turn.proposal intent)")
    lines.append("Digits in this report are redacted. Jev does not affect decide().")
    lines.append(
        "Agreement maps Haiku / increment-0 names onto Choice "
        "(estudio_sin_orden→estudio_request, faq_hours→horarios_request, …)."
    )
    lines.append("")
    lines.append(f"n (jev.shadow lines): {summary['n']}")
    lines.append(f"compared (both labels present): {summary['compared']}")
    lines.append(f"uncompared (turn_intent or jev_choice missing): {summary['uncompared']}")
    rate = summary["agreement_rate"]
    if rate is None:
        lines.append("agreement rate: — (no compared rows; numbers pending live traffic)")
    else:
        lines.append(f"agreement rate: {rate:.1%} ({summary['agrees']}/{summary['compared']})")
    lines.append("")
    lines.append("Confusion (rows = turn_intent canonical, columns = jev_choice canonical)")
    labels = _labels_in_use(summary)
    # Drop labels that never appear in the (canonical) confusion, keep catalog order.
    confusion: Counter[tuple[str, str]] = summary["confusion"]
    observed = {row for (row, col), n in confusion.items() if n} | {
        col for (row, col), n in confusion.items() if n
    }
    used = [label for label in labels if label in observed]
    if not used:
        lines.append("  (empty — no labels observed)")
    else:
        header = "turn_intent".ljust(20) + "".join(f"{label[:10]:>11}" for label in used)
        lines.append(header)
        for row in used:
            cells = "".join(f"{confusion[(row, col)]:>11}" for col in used)
            lines.append(row.ljust(20) + cells)
    lines.append("")
    lines.append("Confidence buckets (jev_confidence; not a correctness score)")
    lines.append(f"{'bucket':<12} {'n':>6} {'compared':>10} {'agree':>8} {'rate':>8}")
    for label, _lo, _hi in _CONFIDENCE_BUCKETS:
        n_b, compared_b, agrees_b = summary["buckets"][label]
        rate_s = f"{agrees_b / compared_b:.1%}" if compared_b else "—"
        lines.append(f"{label:<12} {n_b:>6} {compared_b:>10} {agrees_b:>8} {rate_s:>8}")
    n_u, compared_u, agrees_u = summary["buckets"]["unknown"]
    if n_u:
        rate_s = f"{agrees_u / compared_u:.1%}" if compared_u else "—"
        lines.append(f"{'unknown':<12} {n_u:>6} {compared_u:>10} {agrees_u:>8} {rate_s:>8}")
    lines.append("")
    lines.append("Jev choice counts: " + _count_line(summary["jev_labels"]))
    lines.append("turn_intent counts: " + _count_line(summary["turn_labels"]))
    return "\n".join(lines) + "\n"


def _count_line(counter: Counter[str]) -> str:
    if not counter:
        return "(none)"
    return ", ".join(f"{label}={n}" for label, n in counter.most_common())


def iter_records(stream: TextIO) -> Iterable[dict]:
    for raw in stream:
        record = parse_line(raw)
        if record is None:
            continue
        yield redact_digits(record)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--file",
        "-f",
        type=Path,
        help="JSONL of structlog lines. Default: stdin.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    if args.file is not None:
        with args.file.open(encoding="utf-8") as handle:
            summary = summarize(iter_records(handle))
    else:
        summary = summarize(iter_records(sys.stdin))
    sys.stdout.write(format_report(summary))


if __name__ == "__main__":
    main()
