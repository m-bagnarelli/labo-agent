"""What a golden run measured, as JSON and Markdown (`--report DIR`).

Per scenario: the outcome, whether the expected tools were called, steps
(model calls), seconds and cost. Tool names come from the engine's own
per-turn transcript, not from what the model says it did."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

# USD per million tokens, claude-sonnet-5 (platform.claude.com/docs/en/about-claude/pricing,
# read 2026-12-21). Cache writes use the 5-minute rate.
PRICES = {"input": 2.0, "cache_write": 2.5, "cache_read": 0.2, "output": 10.0}


def cost(usage: dict) -> float:
    return sum(usage[kind] * price for kind, price in PRICES.items()) / 1_000_000


def tools_used(payloads: list[dict]) -> tuple[list[str], int]:
    """Tool names in call order, and how many calls returned an error."""
    calls = [
        call
        for payload in payloads
        for turn in [payload, *(payload.get("followups") or [])]
        for step in turn.get("transcript") or []
        for call in step.get("tools") or []
    ]
    return [c["name"] for c in calls], sum(bool(c["error"]) for c in calls)


def selection_ok(expected: list[str] | None, used: list[str]) -> bool | None:
    """Every expected tool was called; with none expected, none was."""
    if expected is None:
        return None
    return set(expected) <= set(used) if expected else not used


def _commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], capture_output=True, text=True, check=False
        ).stdout.strip()

    dirty = " (con cambios sin commitear)" if git("status", "--porcelain", "-uno") else ""
    return git("rev-parse", "--short", "HEAD") + dirty


def summarize(rows: list[dict]) -> dict:
    judged = [r["tool_selection"] for r in rows if r["tool_selection"] is not None]
    return {
        "scenarios": len(rows),
        "task_success": sum(r["passed"] for r in rows),
        "tool_selection": sum(judged),
        "tool_selection_of": len(judged),
        "tool_errors": sum(r["tool_errors"] for r in rows),
        "model_calls": sum(r["steps"] for r in rows),
        "seconds_mean": round(sum(r["seconds"] for r in rows) / len(rows), 1),
        "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
    }


def write(folder: Path, rows: list[dict], model: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    total = summarize(rows)
    run = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": _commit(),
        "model": model,
        "summary": total,
        "scenarios": rows,
    }
    (folder / "resultados.json").write_text(
        json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    def yes(value: bool | None) -> str:
        return "—" if value is None else "sí" if value else "no"

    lines = [
        "# Resultados de la evaluación",
        "",
        f"Fecha: {run['date']} · commit `{run['commit']}` · modelo `{model}`",
        "",
        f"- Tareas resueltas: {total['task_success']}/{total['scenarios']}",
        f"- Herramientas esperadas: {total['tool_selection']}/{total['tool_selection_of']}",
        f"- Llamadas a herramientas con error: {total['tool_errors']}",
        f"- Llamadas al modelo: {total['model_calls']}",
        f"- Tiempo medio por conversación: {total['seconds_mean']} s",
        f"- Costo total: USD {total['cost_usd']:.4f}",
        "",
        "| Caso | Resuelto | Herramientas | Selección | Pasos | Segundos | USD |",
        "|---|---|---|---|---|---|---|",
        *(
            f"| {r['scenario']} | {yes(r['passed'])} | {', '.join(r['tools']) or '—'} "
            f"| {yes(r['tool_selection'])} | {r['steps']} | {r['seconds']} | {r['cost_usd']:.4f} |"
            for r in rows
        ),
    ]
    failed = [r for r in rows if not r["passed"]]
    if failed:
        lines += ["", "## Fallas", ""]
        lines += [f"- {r['scenario']}: {'; '.join(r['failures'])}" for r in failed]
    (folder / "resultados.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
