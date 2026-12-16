"""ASGI composition root: health, WhatsApp webhook, operator SPA, in-process outbox.

This module does not talk to the patient or to LabWin. It builds providers,
the desk engine (ADR 0061) and ``OutboxWorker``, and exposes HTTP.

The webhook stores each message and schedules its conversation's turn in one
transaction (``IngestService``), then returns 200; the worker runs the turn.
A database failure answers 500 so Meta retries; the retry is absorbed by the
``wa_message_id`` dedupe (ADR 0061).

The outbox worker is an asyncio task in this same process
(docs/adr/0003-outbox-worker-in-api-process.md).
"""

import asyncio
from contextlib import asynccontextmanager
from functools import partial

import httpx
import structlog
from fastapi import FastAPI, Request, Response

from app.admin.agendas import router as admin_agendas_router
from app.admin.bookings import router as admin_bookings_router
from app.admin.config import router as admin_config_router
from app.admin.labwin_exports import router as admin_labwin_exports_router
from app.admin.operators import router as admin_operators_router
from app.admin.practice_choice import router as admin_practice_choice_router
from app.admin.practices import aliases_router as admin_practice_aliases_router
from app.admin.practices import router as admin_practices_router
from app.admin.preparations import router as admin_preparations_router
from app.admin.prices import router as admin_prices_router
from app.admin.profile import router as admin_profile_router
from app.admin.router import auth_router as admin_auth_router
from app.admin.router import router as admin_router
from app.admin.session import secrets_match
from app.admin.spa import mount_admin_ui
from app.config import Settings, get_settings
from app.db import create_engine_and_sessionmaker
from app.observability import configure_observability, get_langfuse
from app.providers.georef import GeorefClient
from app.providers.knowledge import KnowledgeProvider
from app.providers.labwin import LabWinProvider
from app.providers.llm import LLMProvider
from app.providers.slack import SlackNotifier
from app.providers.storage import MediaStorage
from app.providers.whatsapp import WhatsAppProvider, parse_webhook, verify_signature
from app.repositories.coverage import CoverageRepository
from app.repositories.practice_aliases import PracticeAliasRepository
from app.repositories.practice_prices import PracticePriceRepository
from app.repositories.practices import PracticeRepository
from app.repositories.study_preparations import StudyPreparationRepository
from app.services.alerts import Alerts, QueueWatch
from app.services.case_expiry import CaseSweeper
from app.services.desk.engine import DeskEngine
from app.services.extraction import ExtractionService
from app.services.gates import ContextAliases, obrasoc_from_coverage
from app.services.ingest import IngestService
from app.services.labwin_tables import LabwinTables
from app.services.practice_catalog import as_nomen_row
from app.services.practice_prices import ParticularPrice
from app.services.study_preparation import Preparation
from app.services.tenant_knowledge import KnowledgeDirectory
from app.workers.outbox import OutboxWorker

log = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app: observability, FSM boot gate, routes, lifespan.

    Pass ``settings`` to override env (tests, scripts). Default is
    ``get_settings()``. Production hides ``/docs``.
    """
    settings = settings or get_settings()
    configure_observability(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Wire providers, start the outbox worker, tear down on exit.

        Optional deps (S3, coverage sheet, the model key) stay ``None`` when
        unconfigured; the desk derives on that path instead of failing at
        boot. ``app.state`` is how ``/admin`` reaches the same objects.
        """
        engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
        # One pooled client for Meta, Sheets, LabWin and Slack: reuses connections
        # (and TLS) across turns. Each provider passes its own timeout per call.
        http = httpx.AsyncClient()
        labwin_factory = partial(LabWinProvider, client=http)
        # One token per environment; each send binds the conversation's own
        # number (ADR 0089).
        whatsapp = WhatsAppProvider(
            access_token=settings.wa_access_token,
            api_version=settings.wa_api_version,
            client=http,
        )
        llm = LLMProvider(
            api_key=settings.anthropic_api_key,
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
            effort=settings.llm_effort or None,
            vision_model=settings.vision_model,
            vision_effort=settings.vision_effort or None,
            vision_max_tokens=settings.vision_max_tokens,
            vision_timeout_seconds=settings.vision_timeout_seconds,
            langfuse=get_langfuse(),
        )
        storage = None
        if settings.s3_configured():
            storage = MediaStorage(
                endpoint=settings.s3_endpoint,
                bucket=settings.s3_bucket,
                access_key_id=settings.s3_access_key_id,
                secret_access_key=settings.s3_secret_access_key,
                region=settings.s3_region,
            )
        # Vision needs a bucket to persist the photo; no S3 → no extraction.
        extraction = (
            ExtractionService(whatsapp=whatsapp, storage=storage, llm=llm)
            if storage is not None
            else None
        )
        google_info = settings.load_google_service_account_info()
        sheets = KnowledgeProvider(
            service_account_info=google_info,
            coverage_sheet_id=settings.coverage_sheet_id,
            ttl_seconds=settings.knowledge_cache_ttl_seconds,
            client=http,
        )
        # Coverage lives in Postgres per tenant; the sheet is only an import
        # source (ADR 0067).
        knowledge = KnowledgeDirectory(sessionmaker)
        # Boot snapshot: a missing token otherwise shows up as failed outbox
        # items minutes later.
        log.info(
            "startup",
            environment=settings.environment,
            writes_paused=settings.writes_paused,
            whatsapp_token_configured=bool(settings.wa_access_token),
            app_secret_configured=bool(settings.wa_app_secret),
            anthropic_key_configured=bool(settings.anthropic_api_key),
            llm_model=settings.llm_model,
            vision_model=settings.vision_model,
            vision_effort=settings.vision_effort,
            langfuse_configured=get_langfuse() is not None,
            google_sheets_configured=google_info is not None,
            media_storage_configured=storage is not None,
            slack_configured=settings.slack_configured(),
            slack_alerts_configured=settings.slack_alerts_configured(),
            llm_effort=settings.llm_effort,
        )
        app.state.settings = settings
        app.state.sessionmaker = sessionmaker
        app.state.storage = storage
        app.state.llm = llm
        app.state.knowledge = knowledge
        # Reads a sheet by link for the panel import (ADR 0067).
        app.state.sheets = sheets
        # Locates home-visit addresses (ADR 0107).
        app.state.georef = GeorefClient(
            http, base_url=settings.georef_url, timeout_seconds=settings.georef_timeout_seconds
        )
        tenants_by_slug = {t.id: t for t in settings.load_tenants()}
        # The panel names the lab before and after login from this config (ADR 0084).
        app.state.tenants = tenants_by_slug
        # A sede naming a LabWin token variable that is unset would talk to
        # LabWin without auth (ADR 0094). The name only, never the value.
        for tenant in tenants_by_slug.values():
            for sede in tenant.sedes:
                if sede.labwin_bearer_token_env and sede.labwin_token() is None:
                    log.warning(
                        "startup.labwin_token_missing",
                        tenant=tenant.id,
                        sede=sede.id,
                        variable=sede.labwin_bearer_token_env,
                    )

        async def practice_aliases(tenant_slug: str) -> dict[str, tuple[str, ...]]:
            async with sessionmaker() as session:
                return await PracticeAliasRepository(session).keys_by_slug(tenant_slug)

        async def context_aliases(tenant_slug: str) -> ContextAliases:
            async with sessionmaker() as session:
                return await PracticeAliasRepository(session).context_by_slug(tenant_slug)

        async def practice_timing(tenant_slug: str) -> dict[str, tuple[tuple[int, ...], int]]:
            async with sessionmaker() as session:
                entries = await PracticeRepository(session).list_by_slug(tenant_slug)
            return {e.abrev: (tuple(e.realization_days), e.turnaround_days) for e in entries}

        async def practice_prices(tenant_slug: str) -> dict[str, ParticularPrice]:
            async with sessionmaker() as session:
                return await PracticePriceRepository(session).by_slug(tenant_slug)

        async def practice_not_done(tenant_slug: str) -> frozenset[str]:
            async with sessionmaker() as session:
                return await PracticeRepository(session).not_done_by_slug(tenant_slug)

        async def study_preparations(tenant_slug: str) -> dict[str, Preparation]:
            async with sessionmaker() as session:
                return await StudyPreparationRepository(session).by_slug(tenant_slug)

        async def catalog_nomen(tenant_slug: str) -> list[dict]:
            async with sessionmaker() as session:
                entries = await PracticeRepository(session).list_by_slug(tenant_slug)
            return [as_nomen_row(entry) for entry in entries]

        async def coverage_obrasoc(tenant_slug: str) -> list[dict]:
            async with sessionmaker() as session:
                entries = await CoverageRepository(session).list_entries_by_slug(tenant_slug)
            return obrasoc_from_coverage(entries)

        tables = LabwinTables(
            tenants_by_slug,
            provider_factory=labwin_factory,
            # The catalog is the Nomen only for the mock (ADR 0071, guarded by
            # `provider.is_mock()`) and for a lab without LabWin's API, which has
            # no provider at all (ADR 0100) \u2014 so it is wired in every environment.
            catalog_nomen=catalog_nomen,
            # The coverage config as the ObraSoc for a lab without LabWin's API (ADR 0100).
            coverage_obrasoc=coverage_obrasoc,
            practice_aliases=practice_aliases,
            context_aliases=context_aliases,
            practice_timing=practice_timing,
            practice_prices=practice_prices,
            practice_not_done=practice_not_done,
            study_preparations=study_preparations,
        )
        # Failure alerts for the developers in Slack (ADR 0095); off without a channel.
        alerts = Alerts(settings)
        desk = DeskEngine(
            sessionmaker,
            llm=llm if settings.anthropic_api_key else None,
            knowledge_for=knowledge.for_tenant,
            tables=tables,
            tenants_by_slug=tenants_by_slug,
            whatsapp=whatsapp,
            extraction=extraction,
            reset_command_enabled=settings.environment != "production",  # ADR 0016
            history_limit=settings.desk_history_limit,
            max_steps=settings.desk_max_steps,
            supersede_window_seconds=settings.turn_supersede_seconds,
            labwin_factory=labwin_factory,
            alerts=alerts,
            georef=app.state.georef,
        )
        app.state.desk = desk
        app.state.tables = tables
        app.state.extraction = extraction
        app.state.ingest = IngestService(
            sessionmaker,
            debounce_seconds=settings.turn_debounce_seconds,
            max_wait_seconds=settings.turn_max_wait_seconds,
        )
        slack = SlackNotifier(settings, client=http)
        worker = OutboxWorker(
            sessionmaker, settings, whatsapp, desk=desk, slack=slack, alerts=alerts
        )
        worker_task = asyncio.create_task(worker.run_forever())
        sweeper = CaseSweeper(sessionmaker, settings.case_sweep_interval_seconds)
        sweeper_task = asyncio.create_task(sweeper.run_forever())
        watch = QueueWatch(sessionmaker, settings, slack)
        watch_task = asyncio.create_task(watch.run_forever())
        try:
            yield
        finally:
            worker.stop()
            sweeper.stop()
            watch.stop()
            worker_task.cancel()
            sweeper_task.cancel()
            watch_task.cancel()
            await asyncio.gather(worker_task, sweeper_task, watch_task, return_exceptions=True)
            langfuse = get_langfuse()
            if langfuse is not None:
                # Spans batch on a background thread; skip this and a deploy
                # loses its last traces.
                langfuse.shutdown()
            await http.aclose()
            await engine.dispose()

    app = FastAPI(
        title="labo-agent",
        docs_url=None if settings.environment == "production" else "/docs",
        lifespan=lifespan,
    )

    app.include_router(admin_auth_router)
    app.include_router(admin_router)
    app.include_router(admin_config_router)
    app.include_router(admin_practices_router)
    app.include_router(admin_practice_aliases_router)
    app.include_router(admin_practice_choice_router)
    app.include_router(admin_prices_router)
    app.include_router(admin_preparations_router)
    app.include_router(admin_agendas_router)
    app.include_router(admin_bookings_router)
    app.include_router(admin_labwin_exports_router)
    app.include_router(admin_profile_router)
    app.include_router(admin_operators_router)
    # After /admin so the API keeps the prefix (ADR 0027).
    mount_admin_ui(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Liveness for Railway / load balancers. Does not check Postgres or Meta."""
        return {"status": "ok", "environment": settings.environment}

    @app.get("/webhook/whatsapp")
    async def verify_webhook(request: Request) -> Response:
        """Meta subscription handshake: echo ``hub.challenge`` when the token
        matches (constant-time; an unset ``WA_VERIFY_TOKEN`` never matches)."""
        params = request.query_params
        if params.get("hub.mode") == "subscribe" and secrets_match(
            params.get("hub.verify_token", ""), settings.wa_verify_token
        ):
            return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
        log.warning("webhook.verification_rejected")
        return Response(status_code=403)

    @app.post("/webhook/whatsapp")
    async def receive_webhook(request: Request) -> Response:
        """Accept a Meta callback: verify signature, store + schedule, return 200.

        Signature is mandatory outside ``local``. Status callbacks with no
        messages still get 200 so Meta does not retry the batch.
        """
        raw_body = await request.body()
        if not settings.wa_app_secret:
            # Public webhook: skip the HMAC only on a local box.
            if settings.environment != "local":
                log.error("webhook.rejected_missing_app_secret")
                return Response(status_code=403)
            log.warning("webhook.signature_check_skipped")
        elif not verify_signature(
            settings.wa_app_secret, raw_body, request.headers.get("X-Hub-Signature-256")
        ):
            log.warning("webhook.bad_signature")
            return Response(status_code=403)

        payload = await request.json()
        messages = parse_webhook(payload)
        for message in messages:
            await app.state.ingest.accept(message)
        return Response(status_code=200)

    return app


app = create_app()
