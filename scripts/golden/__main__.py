"""Run the golden conversations against the live model (ADR 0061 §8).

    docker compose up -d
    ANTHROPIC_API_KEY=... python -m scripts.golden [--only name ...]

Each scenario drives the real desk engine, ingest and repositories against
the local database. The model is real; vision is scripted by the scenario;
coverage comes from `fixtures/knowledge_coverage.json`. A scenario runs on
labdemo unless it names another laboratory (`Scenario.tenant`); every
laboratory reads its practice catalog from the local database, as the app
does (ADR 0109). `written` means the order reached the sede's LabWin TXT
queue: its `labwin_writes` row says `preingreso`.
The outbox worker is simulated in-process so the run is deterministic in
order: turns, photo reads, writes and sends happen one after another.

Refuses to run unless DATABASE_URL points at localhost: it resets the
golden conversations it uses. Costs money (one model call per step);
the run prints tokens used.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select, text

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.domain.agenda import DistanceBand, HomeVisit, InsurerScheduled, Place
from app.models import (
    Agenda,
    AgendaBooking,
    Conversation,
    LabwinWrite,
    Order,
    OutboxItem,
    Request,
    Sede,
    Tenant,
    TurnDebug,
    WhatsAppNumber,
)
from app.providers.georef import Area, Located
from app.providers.knowledge import CoverageEntry, normalize
from app.providers.llm import LLMProvider
from app.providers.whatsapp import InboundMessage, parse_webhook
from app.repositories.messages import MessageRepository
from app.repositories.outbox import (
    OUTBOX_TYPE_LABWIN_CREATE,
    OUTBOX_TYPE_ORDER_EXTRACT,
    OUTBOX_TYPE_SEND_TEXT,
    OutboxRepository,
)
from app.repositories.practice_aliases import PracticeAliasRepository
from app.repositories.practices import PracticeRepository
from app.services.case_expiry import expire_idle_cases
from app.services.desk import choices as options
from app.services.desk import templates
from app.services.desk.engine import DeskEngine
from app.services.gates import ContextAliases, obrasoc_from_coverage
from app.services.ingest import IngestService
from app.services.labwin_tables import LabwinTables
from app.services.practice_catalog import as_nomen_row
from app.services.practice_prices import ParticularPrice
from app.services.reset import reset_conversation
from app.services.study_preparation import Preparation

from . import report
from .scenarios import SCENARIOS, Later, Photo, Scenario, Tap

FIXTURES = Path(__file__).parent / "fixtures"
DEFAULT_TENANT = "labdemo"


class FixtureKnowledge:
    """Coverage fixture, same shape as the Postgres list."""

    def __init__(self) -> None:
        raw = json.loads((FIXTURES / "knowledge_coverage.json").read_text())
        self._coverage = [CoverageEntry(**row) for row in raw]

    async def list_coverage(self) -> list[CoverageEntry]:
        return self._coverage


async def _fixture_timing(_slug: str) -> dict[str, tuple[tuple[int, ...], int]]:
    """Days and turnaround the practice catalog would give (ADR 0074)."""
    raw = json.loads((FIXTURES / "practice_timing.json").read_text())
    rows = {abrev: value for abrev, value in raw.items() if abrev[0] != "_"}
    return {abrev: (tuple(days), turnaround) for abrev, (days, turnaround) in rows.items()}


async def _fixture_prices(_slug: str) -> dict[str, ParticularPrice]:
    """Particular prices the laboratory's list would give (ADR 0096)."""
    raw = json.loads((FIXTURES / "practice_prices.json").read_text())
    rows = {key: value for key, value in raw.items() if key[0] != "_"}
    return {
        key: ParticularPrice(written, amount, date(2026, 3, 7))
        for key, (written, amount) in rows.items()
    }


async def _fixture_preparations(_slug: str) -> dict[str, Preparation]:
    """Preparation texts the laboratory's panel would give (ADR 0108)."""
    raw = json.loads((FIXTURES / "study_preparations.json").read_text())
    rows = {abrev: value for abrev, value in raw.items() if abrev[0] != "_"}
    return {abrev: Preparation(title, body) for abrev, (title, body) in rows.items()}


_GEOREF_AREAS = {
    "avellaneda": Area("Avellaneda", "06035", "06", -34.678, -58.341),
    "bernal": Area("Bernal", "06658", "06", -34.7109, -58.2834),
    "la plata": Area("La Plata", "06441", "06", -34.9214, -57.9545),
}


class FixtureGeoref:
    """Georef for golden: Avellaneda (one Mitre 1000, two San Martín 300),
    Bernal (no streets) and La Plata (beyond the last band). Never the API."""

    async def areas(self, locality: str, near=None):
        area = _GEOREF_AREAS.get(locality.strip().lower())
        return [area] if area else []

    async def addresses(self, address: str, area: Area):
        # Accents aside, as Georef reads them: the model writes «San Martín» or «San Martin».
        street = normalize(address.strip())
        if area.name == "Avellaneda" and street.startswith("mitre"):
            return [
                Located("AV BARTOLOME MITRE 1000, Avellaneda, Buenos Aires", -34.6655, -58.3622)
            ]
        if area.name == "Avellaneda" and street.startswith("san martin"):
            return [
                Located("140 SAN MARTIN 300, Avellaneda, Buenos Aires", -34.6700, -58.3500),
                Located("52 SAN MARTIN 300, Avellaneda, Buenos Aires", -34.6800, -58.3600),
            ]
        return []


GOLDEN_AGENDA = "Golden: domicilios"
GOLDEN_HOME_VISIT = HomeVisit(
    origin=Place(
        written="Av. Calchaquí 4666",
        locality="Quilmes Oeste",
        normalized="AV CALCHAQUI 4666, Quilmes, Buenos Aires",
        lat=-34.76656889077906,
        lon=-58.27344615340555,
        exact=True,
    ),
    sede_id="sede-centro",
    bands=[
        DistanceBand(up_to_km=4, amount=5000),
        DistanceBand(up_to_km=8, amount=10000),
        DistanceBand(up_to_km=16, amount=30000),
        DistanceBand(up_to_km=25, amount=64800),
    ],
    exempt_insurers=["apres"],
    insurer_scheduled=[
        InsurerScheduled(
            key="galeno", text="Con GALENO el domicilio lo pedís llamando al 0800-555-0000."
        )
    ],
)


async def _golden_agenda(sm, tenant_id, *, active: bool) -> None:
    """labdemo's home-visit agenda exists only while a home-visit scenario
    runs: every other scenario keeps the prompt without it (ADR 0107)."""
    async with sm() as session, session.begin():
        row = (
            await session.execute(
                select(Agenda).where(Agenda.tenant_id == tenant_id, Agenda.name == GOLDEN_AGENDA)
            )
        ).scalar_one_or_none()
        if row is None:
            if not active:
                return
            row = Agenda(
                id=uuid.uuid4(), tenant_id=tenant_id, name=GOLDEN_AGENDA, kind="home_visit"
            )
            session.add(row)
        row.active = active
        row.slot_minutes = 300
        row.notice_days = 1
        row.window_days = 7
        row.hours = [
            {"weekday": d, "first": "07:00", "last": "07:00", "places": None} for d in range(7)
        ]
        row.patient_text = "Hacemos extracciones a domicilio todos los días de 7 a 12."
        row.home_visit = GOLDEN_HOME_VISIT.model_dump(mode="json")


class ScriptedVision:
    def __init__(self) -> None:
        self.queue: list = []

    async def extract_photo(self, **_: object):
        return self.queue.pop(0)


class MeteredLLM:
    def __init__(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.usage = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "calls": 0}

    async def desk_turn(self, **kwargs):
        response = await self._inner.desk_turn(**kwargs)
        u = response.usage
        self.usage["calls"] += 1
        self.usage["input"] += u.input_tokens
        self.usage["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        self.usage["output"] += u.output_tokens
        return response


@dataclass
class Run:
    replies: list[str] = field(default_factory=list)
    closed_at_turn: int | None = None
    offered: list[options.Choices] = field(default_factory=list)


def _tap(run: Run, tap: Tap, *, wa_id: str, phone: str, wa_number: str) -> InboundMessage:
    """The tap as Meta posts it, through the real webhook parser."""
    last = run.offered[-1] if run.offered else None
    option = next(
        (
            o
            for o in (last.options if last else ())
            if tap.option.lower() in o.title.lower() or tap.option.lower() in o.reply.lower()
        ),
        None,
    )
    if option is None:
        raise RuntimeError(f"tap {tap.option!r}: not among the last options offered")
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": wa_number},
                            "messages": [
                                {
                                    "id": wa_id,
                                    "from": phone,
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "list_reply",
                                        "list_reply": {"id": option.reply, "title": option.title},
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }
    return parse_webhook(payload)[0]


def _conversation_on(wa_number: str, phone: str):
    """The scenario's conversation on the number golden writes to: the same
    phone may have older ones on a number labdemo held before (ADR 0089)."""
    return (
        select(Conversation.id)
        .join(WhatsAppNumber, WhatsAppNumber.id == Conversation.whatsapp_number_id)
        .where(WhatsAppNumber.phone_number_id == wa_number, Conversation.wa_phone == phone)
    )


async def drive(ctx, scenario: Scenario, phone: str, run: Run) -> tuple[Run, object]:
    """Play the scenario; `run` collects the replies, so a crash still shows them."""
    sm, desk, ingest, vision, wa_number = ctx
    async with sm() as session, session.begin():
        existing = (await session.execute(_conversation_on(wa_number, phone))).scalar_one_or_none()
        if existing is not None:
            await reset_conversation(session, existing)

    counter = 0
    conversation_id = None
    for index, turn in enumerate(scenario.turns, start=1):
        if isinstance(turn, Later):
            await _later(sm, conversation_id, turn.hours)
            continue
        for item in turn if isinstance(turn, list) else [turn]:
            counter += 1
            # The number too: a phone is reused across laboratories, and the
            # reset only clears the conversation on this number.
            wa_id = f"wamid.golden.{wa_number}.{phone}.{counter}"
            if isinstance(item, Tap):
                message = _tap(run, item, wa_id=wa_id, phone=phone, wa_number=wa_number)
            elif isinstance(item, Photo):
                vision.queue.append(item.reads_as)
                message = InboundMessage(
                    wa_message_id=wa_id,
                    from_phone=phone,
                    phone_number_id=wa_number,
                    type="pdf" if item.pdf else "image",
                    media_id=f"media-{counter}",
                )
            else:
                message = InboundMessage(
                    wa_message_id=wa_id,
                    from_phone=phone,
                    phone_number_id=wa_number,
                    type="text",
                    text=item,
                )
            await ingest.accept(message)
        if conversation_id is None:
            async with sm() as session:
                conversation_id = (
                    await session.execute(_conversation_on(wa_number, phone))
                ).scalar_one()
        await drain(sm, desk, conversation_id, run)
        if run.closed_at_turn is None:
            async with sm() as session:
                status = (
                    await session.execute(
                        select(Request.status)
                        .where(Request.conversation_id == conversation_id)
                        .order_by(Request.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if status in ("DONE", "HUMAN"):
                run.closed_at_turn = index
    return run, conversation_id


async def _later(sm, conversation_id, hours: float) -> None:
    """Move everything the conversation holds `hours` into the past, then run
    the case sweep as the API would (ADR 0090)."""
    shift = f"interval '{float(hours)} hours'"
    async with sm() as session, session.begin():
        for table, columns in (
            ("messages", ("created_at",)),
            ("requests", ("created_at", "updated_at")),
            ("orders", ("created_at",)),
            ("case_resolutions", ("created_at",)),
            ("turn_debug", ("created_at", "updated_at")),
            ("outbox", ("created_at",)),
        ):
            sets = ", ".join(f"{c} = {c} - {shift}" for c in columns)
            await session.execute(
                text(f"UPDATE {table} SET {sets} WHERE conversation_id = :id"),
                {"id": conversation_id},
            )
        await session.execute(
            text(
                f"UPDATE conversations SET created_at = created_at - {shift}, "
                f"case_started_at = case_started_at - {shift}, "
                f"state_changed_at = state_changed_at - {shift} WHERE id = :id"
            ),
            {"id": conversation_id},
        )
    await expire_idle_cases(sm)


async def drain(sm, desk, conversation_id, run: Run) -> None:
    """Play the worker for one conversation until its queue is empty."""
    for _ in range(20):
        async with sm() as session, session.begin():
            items = (
                (
                    await session.execute(
                        select(OutboxItem)
                        .where(
                            OutboxItem.conversation_id == conversation_id,
                            OutboxItem.status == "pending",
                        )
                        .order_by(OutboxItem.id)
                    )
                )
                .scalars()
                .all()
            )
            for item in items:
                item.status = "processing"
            claimed = [(i.id, i.type, dict(i.payload)) for i in items]
        if not claimed:
            return
        for item_id, item_type, payload in claimed:
            if item_type == OUTBOX_TYPE_SEND_TEXT:
                run.replies.append(payload["body"])
                offered = options.Choices.from_payload(payload.get("choices"))
                if offered is not None:
                    run.offered.append(offered)
                async with sm() as session, session.begin():
                    await MessageRepository(session).append_outbound(
                        conversation_id=conversation_id,
                        type="text",
                        content=options.as_text(payload["body"], offered),
                    )
            elif item_type == OUTBOX_TYPE_ORDER_EXTRACT:
                await desk.process_extraction(payload, outbox_item_id=item_id)
            elif item_type == OUTBOX_TYPE_LABWIN_CREATE:
                await desk.process_write(payload, outbox_item_id=item_id)
            else:
                await desk.process_turn(payload, attempts=0, max_attempts=1)
            async with sm() as session, session.begin():
                row = await session.get(OutboxItem, item_id)
                if row is not None:
                    await OutboxRepository(session).mark_done(row)


async def evaluate(sm, scenario: Scenario, run: Run, conversation_id) -> list[str]:
    e = scenario.expect
    failures: list[str] = []
    async with sm() as session:
        requests = (
            (
                await session.execute(
                    select(Request)
                    .where(Request.conversation_id == conversation_id)
                    .order_by(Request.created_at)
                )
            )
            .scalars()
            .all()
        )
        writes = (
            await session.execute(
                select(LabwinWrite, Sede.slug)
                .join(Order, Order.id == LabwinWrite.order_id)
                .join(Sede, Sede.id == LabwinWrite.sede_id)
                .where(Order.conversation_id == conversation_id, LabwinWrite.status == "preingreso")
            )
        ).all()
        state = (await session.get(Conversation, conversation_id)).state
        booked = (
            await session.execute(
                select(AgendaBooking.id).where(
                    AgendaBooking.conversation_id == conversation_id,
                    AgendaBooking.status == "booked",
                )
            )
        ).first() is not None
    last = requests[-1] if requests else None
    status = last.status if last else "NONE"

    def check(ok: bool, what: str) -> None:
        if not ok:
            failures.append(what)

    if e.request_status is not None:
        check(status == e.request_status, f"request status {status} != {e.request_status}")
    if e.request_kind is not None:
        kind = last.kind if last else None
        check(kind == e.request_kind, f"request kind {kind} != {e.request_kind}")
    if e.requests is not None:
        check(len(requests) == e.requests, f"{len(requests)} requests != {e.requests}")
    if e.written is not None:
        check(bool(writes) == e.written, f"written={bool(writes)} != {e.written}")
    if e.hclin is not None:
        hclin = writes[-1][0].payload.get("HClin") if writes else None
        check(hclin == e.hclin, f"HClin {hclin} != {e.hclin}")
    if e.sede is not None:
        if writes:
            sede = writes[-1][1]
        else:
            slot = (last.slots or {}).get("sede_id") if last else None
            sede = slot.get("value") if isinstance(slot, dict) else None
        check(sede == e.sede, f"sede {sede} != {e.sede}")
    if e.booked is not None:
        check(booked == e.booked, f"booked={booked} != {e.booked}")
    if e.derived is not None:
        derived = state == "DERIVADO_HUMANO"
        check(derived == e.derived, f"derived={derived} != {e.derived}")
    # The welcome intro is its own bubble on nearly every run; keep it out of
    # the text checks so its words neither satisfy nor trip a needle.
    intros = {
        templates.welcome_intro(t.name, t.assistant_name) for t in get_settings().load_tenants()
    }
    joined = "\n".join(r for r in run.replies if r not in intros).lower()
    for needle in e.reply_contains:
        check(needle.lower() in joined, f"no reply contains {needle!r}")
    for needle in e.reply_excludes:
        check(needle.lower() not in joined, f"a reply contains {needle!r}")
    titles = [o.title.lower() for c in run.offered for o in c.options]
    for needle in e.offered:
        check(any(needle.lower() in t for t in titles), f"no option offered {needle!r}")
    for needle in e.not_offered:
        check(not any(needle.lower() in t for t in titles), f"an option offered {needle!r}")
    if e.first_reply_starts is not None:
        first = run.replies[0] if run.replies else ""
        check(first.startswith(e.first_reply_starts), "first reply does not start with greeting")
    if e.greetings is not None:
        greeted = sum(1 for r in run.replies if r.startswith("👋"))
        check(greeted == e.greetings, f"{greeted} greetings != {e.greetings}")
    if e.replies is not None:
        check(len(run.replies) == e.replies, f"{len(run.replies)} replies != {e.replies}")
    if e.max_turns is not None:
        check(
            run.closed_at_turn is not None and run.closed_at_turn <= e.max_turns,
            f"closed at turn {run.closed_at_turn}, max {e.max_turns}",
        )
    return failures


async def _first_number(sm, slug: str) -> tuple[uuid.UUID, str]:
    """The laboratory's id and first WhatsApp number: golden writes to it (ADR 0089)."""
    async with sm() as session:
        tenant_row = (
            await session.execute(select(Tenant).where(Tenant.slug == slug))
        ).scalar_one_or_none()
        wa_number = (
            (
                await session.execute(
                    select(WhatsAppNumber.phone_number_id)
                    .where(WhatsAppNumber.tenant_id == tenant_row.id)
                    .order_by(WhatsAppNumber.created_at)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if tenant_row
            else None
        )
    if wa_number is None:
        sys.exit(
            f"golden: {slug} has no WhatsApp number; run "
            "TENANTS_CONFIG_PATH=tenants.staging.json python -m scripts.seed_tenants"
        )
    return tenant_row.id, wa_number


def _refuse_non_local(url: str) -> None:
    host = urlparse(url.replace("+asyncpg", "")).hostname
    if host not in ("localhost", "127.0.0.1"):
        sys.exit(f"golden: DATABASE_URL host is {host!r}; refusing to reset conversations there")


async def _measure(sm, conversation_id, before: dict, after: dict, started: float) -> dict:
    """The run's numbers for the report; read before the next scenario resets."""
    payloads: list[dict] = []
    if conversation_id is not None:
        async with sm() as session:
            query = (
                select(TurnDebug.haiku)
                .where(TurnDebug.conversation_id == conversation_id)
                .order_by(TurnDebug.created_at)
            )
            payloads = list((await session.execute(query)).scalars())
    tools, errors = report.tools_used(payloads)
    usage = {kind: after[kind] - before[kind] for kind in after}
    return {
        "tools": tools,
        "tool_errors": errors,
        "steps": usage["calls"],
        "seconds": round(time.monotonic() - started, 1),
        "cost_usd": round(report.cost(usage), 5),
    }


async def main(
    only: list[str], show: bool, dataset: Path | None = None, report_dir: Path | None = None
) -> int:
    expected = (
        {row["scenario"]: row["tools"] for row in json.loads(dataset.read_text())}
        if dataset
        else {}
    )
    only = [*only, *expected]
    if unknown := set(only) - {s.name for s in SCENARIOS}:
        sys.exit(f"golden: no such scenario: {', '.join(sorted(unknown))}")
    settings = get_settings()
    _refuse_non_local(settings.database_url)
    if not settings.anthropic_api_key:
        sys.exit("golden: ANTHROPIC_API_KEY is required")
    engine, sm = create_engine_and_sessionmaker(settings.database_url)
    scenarios = [s for s in SCENARIOS if not only or s.name in only]
    numbers = {
        slug: await _first_number(sm, slug)
        for slug in {DEFAULT_TENANT, *(s.tenant for s in scenarios)}
    }
    tenants = {t.id: t for t in settings.load_tenants()}
    knowledge = FixtureKnowledge()

    async def catalog_nomen(slug: str) -> list[dict]:
        async with sm() as session:
            entries = await PracticeRepository(session).list_by_slug(slug)
        return [as_nomen_row(entry) for entry in entries]

    async def coverage_obrasoc(_slug: str) -> list[dict]:
        return obrasoc_from_coverage(await knowledge.list_coverage())

    # The laboratory's synonyms and «no se hace» marks, as the app reads them:
    # without them golden only matched the catalog's exact names.
    async def practice_aliases(slug: str) -> dict[str, tuple[str, ...]]:
        async with sm() as session:
            return await PracticeAliasRepository(session).keys_by_slug(slug)

    async def context_aliases(slug: str) -> ContextAliases:
        async with sm() as session:
            return await PracticeAliasRepository(session).context_by_slug(slug)

    async def practice_not_done(slug: str) -> frozenset[str]:
        async with sm() as session:
            return await PracticeRepository(session).not_done_by_slug(slug)

    llm = MeteredLLM(
        LLMProvider(
            api_key=settings.anthropic_api_key,
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
            effort=settings.llm_effort or None,
        )
    )
    vision = ScriptedVision()
    desk = DeskEngine(
        sm,
        llm=llm,
        knowledge_for=lambda _slug: knowledge,
        tables=LabwinTables(
            tenants,
            catalog_nomen=catalog_nomen,
            coverage_obrasoc=coverage_obrasoc,
            practice_aliases=practice_aliases,
            context_aliases=context_aliases,
            practice_not_done=practice_not_done,
            practice_timing=_fixture_timing,
            practice_prices=_fixture_prices,
            study_preparations=_fixture_preparations,
        ),
        tenants_by_slug=tenants,
        extraction=vision,
        georef=FixtureGeoref(),
    )
    ingest = IngestService(sm, debounce_seconds=0, max_wait_seconds=0)
    labdemo_id = numbers[DEFAULT_TENANT][0]
    await _golden_agenda(sm, labdemo_id, active=False)

    passed = 0
    rows: list[dict] = []
    for number, scenario in enumerate(scenarios, start=1):
        phone = f"549000000{SCENARIOS.index(scenario):04d}"
        home = "home_visit" in scenario.tags
        run, conversation_id = Run(), None
        before, started = dict(llm.usage), time.monotonic()
        try:
            if home:
                await _golden_agenda(sm, labdemo_id, active=True)
            ctx = (sm, desk, ingest, vision, numbers[scenario.tenant][1])
            run, conversation_id = await drive(ctx, scenario, phone, run)
            failures = await evaluate(sm, scenario, run, conversation_id)
        except Exception as exc:  # noqa: BLE001 — a crash is a failed scenario
            failures = [f"crashed: {exc!r}"]
        finally:
            if home:
                await _golden_agenda(sm, labdemo_id, active=False)
        if report_dir:
            measured = await _measure(sm, conversation_id, before, llm.usage, started)
            rows.append(
                {
                    "scenario": scenario.name,
                    "passed": not failures,
                    "tool_selection": report.selection_ok(
                        expected.get(scenario.name), measured["tools"]
                    ),
                    **measured,
                    "failures": failures,
                }
            )
        mark = "PASS" if not failures else "FAIL"
        passed += not failures
        print(f"[{number:02d}] {mark} {scenario.name}")
        for failure in failures:
            print(f"       - {failure}")
        if show or failures:
            for turn, reply in enumerate(run.replies, start=1):
                print(f"       {turn}> " + reply.replace("\n", "\n          "))
    usage = llm.usage
    print(f"\n{passed}/{len(scenarios)} passed · model calls {usage['calls']}")
    print(
        f"tokens: input {usage['input']}, cache write {usage['cache_write']}, "
        f"cache read {usage['cache_read']}, output {usage['output']}"
    )
    if report_dir and rows:
        report.write(report_dir, rows, settings.llm_model)
        print(f"report: {report_dir / 'resultados.md'}")
    async with sm() as session:
        await session.execute(text("select 1"))
    await engine.dispose()
    return 0 if passed == len(scenarios) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m scripts.golden")
    parser.add_argument("--only", nargs="*", default=[])
    parser.add_argument("--show", action="store_true", help="print every reply")
    parser.add_argument("--dataset", type=Path, help="run a dataset file's scenarios and tools")
    parser.add_argument("--report", type=Path, help="write resultados.json and .md here")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.only, args.show, args.dataset, args.report)))
