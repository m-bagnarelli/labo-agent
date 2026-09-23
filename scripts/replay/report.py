"""Markdown + CSV writers for one replay run."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from .engine import TurnResult
from .metrics import RunSummary
from .redact import maybe_redact


@dataclass(frozen=True)
class ConversationReport:
    conversation_id: str
    tenant_slug: str
    # Raw (or fixture-pre-redacted) WhatsApp id. Masking is applied uniformly
    # by this module's writers based on --unmask, never upstream.
    wa_phone: str
    description: str
    results: list[TurnResult]


def _fmt_delta(delta: dict) -> str:
    if not delta:
        return ""
    parts = [f"{key}: {before!r} → {after!r}" for key, (before, after) in sorted(delta.items())]
    return "; ".join(parts)


def _fmt_cell(value: str | None) -> str:
    if value is None:
        return "*(sin dato)*"
    # Markdown table cells cannot contain a raw newline or pipe.
    return value.replace("|", "\\|").replace("\n", "<br>") or "*(vacío)*"


def write_markdown(
    path: Path, conversations: list[ConversationReport], summary: RunSummary, *, unmask: bool
) -> None:
    lines: list[str] = ["# Replay run", ""]
    lines.append(
        "Digits are masked by default (`--unmask` for a local run). "
        "`old_reply` is `*(sin dato)*` when it could not be recovered — see each row's note."
    )
    lines.append("")
    for conv in conversations:
        phone = maybe_redact(conv.wa_phone, unmask=unmask)
        lines.append(f"## {conv.conversation_id} ({conv.tenant_slug}, {phone})")
        if conv.description:
            lines.append("")
            lines.append(f"> {conv.description}")
        lines.append("")
        lines.append(
            "| # | patient | old_reply | new_reply | old_state → new_state | effects | context delta |"
        )
        lines.append("|---|---|---|---|---|---|---|")
        state_trace = "INICIO"
        for i, result in enumerate(conv.results, start=1):
            patient = maybe_redact(result.patient_text, unmask=unmask)
            old_reply = maybe_redact(result.old_reply, unmask=unmask)
            if old_reply is None and result.old_reply_note:
                old_cell = f"*(sin dato — {result.old_reply_note})*"
            else:
                old_cell = _fmt_cell(old_reply)
            new_reply = maybe_redact(result.new_reply, unmask=unmask)
            new_cell = _fmt_cell(new_reply)
            if result.derived:
                new_cell += f" *(derivado: {result.reason})*" if result.reason else " *(derivado)*"
            transition = f"{state_trace} → {result.new_state}"
            state_trace = result.new_state
            effects = _fmt_cell(", ".join(result.effects) or None)
            delta = _fmt_cell(_fmt_delta(result.context_delta) or None)
            lines.append(
                f"| {i} | {_fmt_cell(patient)} | {old_cell} | {new_cell} | {transition} | {effects} | {delta} |"
            )
        lines.append("")

    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Conversations replayed: {summary.conversations}")
    lines.append(f"- Turns compared: {summary.turns}")
    lines.append(f"- Same reply: {summary.same}")
    lines.append(f"- Different reply: {summary.different}")
    lines.append(f"- Unknown (no ground-truth reply to compare against): {summary.unknown}")
    lines.append(f"- New derives (did not derive before, derives now): {summary.new_derives}")
    lines.append(f"- Lost derives (derived before, does not derive now): {summary.lost_derives}")
    lines.append(
        f"- Re-asked slots (sede/DNI asked again after the patient already gave it): {summary.re_asked_slots}"
    )
    lines.append(
        f"- Enqueue writes (`labwin_create_order` decided, never POSTed): {summary.enqueue_writes}"
    )
    lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_csv(path: Path, conversations: list[ConversationReport], *, unmask: bool) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "conversation_id",
                "tenant_slug",
                "wa_phone_redacted",
                "turn_index",
                "patient_text",
                "old_reply",
                "old_reply_note",
                "new_reply",
                "new_state",
                "derived",
                "reason",
                "effects",
                "context_delta",
            ]
        )
        for conv in conversations:
            phone = maybe_redact(conv.wa_phone, unmask=unmask)
            for i, result in enumerate(conv.results, start=1):
                writer.writerow(
                    [
                        conv.conversation_id,
                        conv.tenant_slug,
                        phone,
                        i,
                        maybe_redact(result.patient_text, unmask=unmask),
                        maybe_redact(result.old_reply, unmask=unmask),
                        result.old_reply_note or "",
                        maybe_redact(result.new_reply, unmask=unmask),
                        result.new_state,
                        result.derived,
                        result.reason,
                        ",".join(result.effects),
                        _fmt_delta(result.context_delta),
                    ]
                )


def write_summary_csv(path: Path, summary: RunSummary) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "conversation_id",
                "same",
                "different",
                "unknown",
                "re_asked_slots",
                "old_derived",
                "new_derived",
                "enqueue_writes",
            ]
        )
        for metrics in summary.per_conversation:
            writer.writerow(
                [
                    metrics.conversation_id,
                    metrics.same,
                    metrics.different,
                    metrics.unknown,
                    metrics.re_asked_slots,
                    metrics.old_derived,
                    metrics.new_derived,
                    metrics.enqueue_writes,
                ]
            )
        writer.writerow([])
        writer.writerow(
            [
                "TOTAL",
                summary.same,
                summary.different,
                summary.unknown,
                summary.re_asked_slots,
                "",
                "",
                summary.enqueue_writes,
            ]
        )
        writer.writerow(["new_derives", summary.new_derives])
        writer.writerow(["lost_derives", summary.lost_derives])
        writer.writerow(["enqueue_writes", summary.enqueue_writes])
