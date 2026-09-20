"""Offline replay of the WhatsApp conversation pipeline (Phase 3 of the
mostrador redesign — see docs/adr/0031-replay-tool.md).

Rebuilds real (or fixture) conversations turn by turn and runs each turn
through Phase 4's `decide()` / `render()` (see `scripts/replay/brain_decide.py`)
with every side effect stubbed: no outbox rows, no WhatsApp, no LabWin, no
S3, and — unless `--llm live` is given — no Anthropic call either. Prints
`old_reply | new_reply | old_state → new_state | context delta` per turn to
Markdown and CSV, plus a same/different/derives/re-asked-slots summary.

This script never writes anything: it opens the replay database (when not
`--fixture`) as a **read-only** Postgres session (`REPLAY_DATABASE_URL`,
never the app's own `DATABASE_URL`) and asserts it before running a single
query.

Examples:

    # No database at all — replays the three reference conversations plus
    # the real no-order thread (see scripts/replay/fixtures/).
    python -m scripts.replay --fixture --out /tmp/replay/fixture-run

    # Against a read-only role on staging, from Mariano's laptop:
    REPLAY_DATABASE_URL=postgresql://replay_ro:...@.../labo_agent \\
        python -m scripts.replay --tenant galizia --since 2026-09-01 \\
        --until 2026-09-19 --out /tmp/replay/staging-run --llm live --unmask

See `scripts/replay/models.py` for the `Brain` seam Phase 4/5 swap in without
touching this file, `engine.py`, or `report.py`.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

from .brain_decide import Phase4DecideBrain, build_inbound_service
from .db_source import (
    ReplayDatabaseError,
    assert_read_only,
    build_readonly_engine,
    build_sessionmaker,
    build_tenant_config,
    get_tenant_row,
    load_conversations,
    resolve_database_url,
)
from .engine import replay_conversation
from .fixture_source import load_all_fixtures
from .knowledge_stub import FixtureKnowledgeProvider
from .llm_stub import build_llm
from .metrics import ConversationMetrics, build_run_summary, summarize_conversation
from .report import ConversationReport, write_csv, write_markdown, write_summary_csv


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_argument_group("mode")
    mode.add_argument(
        "--fixture",
        action="store_true",
        help="Replay the fixtures under scripts/replay/fixtures/. No database needed.",
    )
    mode.add_argument("--tenant", help="Tenant slug (DB mode; required unless --fixture).")
    mode.add_argument(
        "--since", help="ISO date/datetime, inclusive lower bound on message time (DB mode)."
    )
    mode.add_argument(
        "--until", help="ISO date/datetime, exclusive upper bound on message time (DB mode)."
    )
    mode.add_argument(
        "--limit",
        type=int,
        default=200,
        help="Max conversations to load in DB mode (default 200).",
    )
    mode.add_argument(
        "--database-url", help="Overrides REPLAY_DATABASE_URL. Never the app's own DATABASE_URL."
    )

    llm = parser.add_argument_group("llm")
    llm.add_argument(
        "--llm",
        choices=("live", "cached", "off"),
        default="off",
        help=(
            "off (default): no Anthropic call, deterministic stub (StubLLM). "
            "cached: replay a --proposals-cache dump, falling back to the stub. "
            "live: real LLMProvider calls for text turns only (never vision)."
        ),
    )
    llm.add_argument(
        "--proposals-cache",
        type=Path,
        help=(
            "JSON cache for --llm cached/off (see llm_stub.CachedLLM). "
            "In --fixture mode, defaults to scripts/replay/fixtures/proposals_reference.json "
            "so --llm off still carries the authored TurnProposal entities Phase 2 needs."
        ),
    )

    out = parser.add_argument_group("output")
    out.add_argument(
        "--out",
        required=True,
        type=Path,
        help="Output path prefix, e.g. /tmp/replay/run1 -> run1.md, run1.csv, run1.summary.csv",
    )
    out.add_argument("--format", choices=("md", "csv", "both"), default="both")
    out.add_argument(
        "--unmask",
        action="store_true",
        help="Do not mask digits (DNI, phone numbers) in output. Local use only — never for "
        "output that leaves the machine.",
    )
    return parser.parse_args(argv)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def _replay_one(
    tenant_config,
    knowledge,
    llm_mode,
    proposals_cache,
    conversation_id,
    tenant_slug,
    turns,
    old_replies,
):
    """Builds one throwaway `InboundService` + `Phase4DecideBrain` per
    conversation. Cheap (no I/O in the constructor) and keeps every
    conversation's simulated state fully isolated — no risk of one
    conversation's context leaking into the next by way of a shared
    instance."""
    llm = build_llm(llm_mode, tenant=tenant_config, proposals_cache=proposals_cache)
    service, order_store = build_inbound_service(tenant_config, knowledge, llm)
    brain = Phase4DecideBrain(service, order_store)
    return await replay_conversation(brain, tenant_slug, conversation_id, turns, old_replies)


async def _run_fixture_mode(
    args: argparse.Namespace,
) -> tuple[list[ConversationReport], list[ConversationMetrics]]:
    if args.proposals_cache is None:
        default_cache = Path(__file__).resolve().parent / "fixtures" / "proposals_reference.json"
        if default_cache.is_file():
            args.proposals_cache = default_cache
    fixtures = load_all_fixtures()
    if not fixtures:
        raise SystemExit("no fixtures found under scripts/replay/fixtures/")
    knowledge = FixtureKnowledgeProvider()
    reports: list[ConversationReport] = []
    metrics: list[ConversationMetrics] = []
    for fixture in fixtures:
        results = await _replay_one(
            fixture.tenant_config,
            knowledge,
            args.llm,
            args.proposals_cache,
            fixture.conversation_id,
            fixture.tenant_slug,
            fixture.turns,
            fixture.old_replies,
        )
        reports.append(
            ConversationReport(
                conversation_id=fixture.conversation_id,
                tenant_slug=fixture.tenant_slug,
                wa_phone=fixture.wa_phone_redacted,
                description=f"[{fixture.source}] {fixture.description}",
                results=results,
            )
        )
        metrics.append(
            summarize_conversation(
                fixture.conversation_id,
                results,
                fixture.tenant_config,
                fixture.final_old_state or "",
            )
        )
    return reports, metrics


async def _run_db_mode(
    args: argparse.Namespace,
) -> tuple[list[ConversationReport], list[ConversationMetrics]]:
    if not args.tenant:
        raise SystemExit("--tenant is required in DB mode (or pass --fixture)")
    database_url = resolve_database_url(args.database_url)
    engine = build_readonly_engine(database_url)
    reports: list[ConversationReport] = []
    metrics: list[ConversationMetrics] = []
    try:
        await assert_read_only(engine)
        sessionmaker = build_sessionmaker(engine)
        async with sessionmaker() as session:
            tenant_row = await get_tenant_row(session, args.tenant)
            tenant_config = await build_tenant_config(session, tenant_row)
            conversations = await load_conversations(
                session,
                args.tenant,
                tenant_row,
                _parse_date(args.since),
                _parse_date(args.until),
                args.limit,
            )
        knowledge = FixtureKnowledgeProvider()
        for conversation in conversations:
            results = await _replay_one(
                tenant_config,
                knowledge,
                args.llm,
                args.proposals_cache,
                conversation.conversation_id,
                conversation.tenant_slug,
                conversation.turns,
                conversation.old_replies,
            )
            reports.append(
                ConversationReport(
                    conversation_id=conversation.conversation_id,
                    tenant_slug=conversation.tenant_slug,
                    wa_phone=conversation.wa_phone,
                    description=(
                        "real staging conversation "
                        f"(final state at read time: {conversation.final_old_state})"
                    ),
                    results=results,
                )
            )
            metrics.append(
                summarize_conversation(
                    conversation.conversation_id,
                    results,
                    tenant_config,
                    conversation.final_old_state,
                )
            )
    finally:
        await engine.dispose()
    return reports, metrics


async def _amain(args: argparse.Namespace) -> None:
    if args.fixture:
        reports, metrics = await _run_fixture_mode(args)
    else:
        reports, metrics = await _run_db_mode(args)

    summary = build_run_summary(metrics, sum(len(r.results) for r in reports))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.format in ("md", "both"):
        md_path = args.out.with_suffix(".md")
        write_markdown(md_path, reports, summary, unmask=args.unmask)
        print(f"wrote {md_path}")
    if args.format in ("csv", "both"):
        csv_path = args.out.with_suffix(".csv")
        summary_csv_path = args.out.with_suffix(".summary.csv")
        write_csv(csv_path, reports, unmask=args.unmask)
        write_summary_csv(summary_csv_path, summary)
        print(f"wrote {csv_path}")
        print(f"wrote {summary_csv_path}")

    print(
        f"\nconversations={summary.conversations} turns={summary.turns} "
        f"same={summary.same} different={summary.different} unknown={summary.unknown} "
        f"new_derives={summary.new_derives} lost_derives={summary.lost_derives} "
        f"re_asked_slots={summary.re_asked_slots}"
    )


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    if args.fixture and args.tenant:
        raise SystemExit("--fixture and --tenant are mutually exclusive")
    try:
        asyncio.run(_amain(args))
    except ReplayDatabaseError as exc:
        raise SystemExit(f"replay: {exc}") from exc


if __name__ == "__main__":
    main()
