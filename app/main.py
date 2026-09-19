"""FastAPI application: health check and the WhatsApp webhook.

The webhook answers 200 as fast as possible and hands processing to a
background task — Meta retries anything slow or non-200, and retries are only
harmless because the inbound pipeline dedupes on wa_message_id.

The outbox worker runs as an asyncio task inside this same process (see
docs/adr/0003-outbox-worker-in-api-process.md).
"""

import asyncio
from contextlib import asynccontextmanager

import structlog
from fastapi import BackgroundTasks, FastAPI, Request, Response

from app.admin.router import auth_router as admin_auth_router
from app.admin.router import router as admin_router
from app.admin.spa import mount_admin_ui
from app.config import Settings, get_settings
from app.db import create_engine_and_sessionmaker
from app.observability import configure_observability, get_langfuse
from app.providers.knowledge import KnowledgeProvider
from app.providers.labwin import LabWinProvider
from app.providers.llm import LLMProvider
from app.providers.storage import MediaStorage
from app.providers.typesafe import TypeSafeProvider
from app.providers.whatsapp import WhatsAppProvider, parse_webhook, verify_signature
from app.services.extraction import ExtractionService
from app.services.gates import GateTables
from app.services.inbound import InboundService, assert_router_edges_are_declared
from app.workers.outbox import OutboxWorker

log = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_observability(settings)
    # Before anything else: the inbound router and the FSM table must agree.
    # They drifted apart silently for two phases (ADR 0017); a failed deploy is
    # the cheap way to find out, a corrupted conversation is the expensive one.
    assert_router_edges_are_declared()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
        whatsapp = WhatsAppProvider(
            access_token=settings.wa_access_token,
            phone_number_id=settings.wa_phone_number_id,
            api_version=settings.wa_api_version,
        )
        llm = LLMProvider(
            api_key=settings.anthropic_api_key,
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
            vision_model=settings.vision_model,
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
        # Shadow extraction needs the full chain (download → bucket → vision);
        # without the bucket there is nothing to persist the photo to. Since
        # F3.1 the service only returns the raw extraction — persistence and
        # the patient-facing outcome happen in the outbox worker.
        extraction = (
            ExtractionService(whatsapp=whatsapp, storage=storage, llm=llm)
            if storage is not None
            else None
        )
        # Jev shadow (increment 0, docs/adr/0029): classifies every inbound
        # text turn in the background and only ever logs the label next to
        # what the code path actually did. None disables the call outright
        # (missing key, or JEV_SHADOW_ENABLED=false) — the flow behaves
        # exactly as before.
        jev = (
            TypeSafeProvider(
                api_key=settings.typesafe_api_key,
                base_url=settings.typesafe_base_url,
                langfuse=get_langfuse(),
            )
            if settings.jev_shadow_active()
            else None
        )

        google_info = settings.load_google_service_account_info()
        knowledge = None
        if google_info is not None and settings.coverage_sheet_id:
            knowledge = KnowledgeProvider(
                service_account_info=google_info,
                coverage_sheet_id=settings.coverage_sheet_id,
                studies_sheet_id=settings.studies_sheet_id,
                studies_file_path=settings.studies_file_path,
                ttl_seconds=settings.knowledge_cache_ttl_seconds,
            )
        # Surfaced at boot rather than at first send: a missing token otherwise
        # only shows up as failed outbox items minutes later.
        log.info(
            "startup",
            environment=settings.environment,
            dry_run=settings.dry_run,
            whatsapp_token_configured=bool(settings.wa_access_token),
            whatsapp_phone_number_id=settings.wa_phone_number_id or None,
            app_secret_configured=bool(settings.wa_app_secret),
            anthropic_key_configured=bool(settings.anthropic_api_key),
            llm_model=settings.llm_model,
            vision_model=settings.vision_model,
            langfuse_configured=get_langfuse() is not None,
            knowledge_configured=knowledge is not None,
            media_storage_configured=storage is not None,
            jev_shadow_enabled=jev is not None,
        )
        app.state.settings = settings
        app.state.sessionmaker = sessionmaker  # read by app/admin/router.py
        app.state.storage = storage  # None without bucket creds; read by /admin/media
        app.state.llm = llm
        app.state.knowledge = knowledge  # None until Google creds + sheet id exist
        tenants_by_slug = {t.id: t for t in settings.load_tenants()}

        async def gates_reader(tenant_slug: str) -> GateTables | None:
            """Pre-write gates (F3.2): read Nomen/ObraSoc/Medicos from any sede
            (their codes are identical across sedes — client-confirmed). None
            when the tenant has no reachable sede: the flow derives rather than
            writing unvalidated."""
            tenant = tenants_by_slug.get(tenant_slug)
            sede = next((s for s in tenant.sedes if s.labwin_base_url), None) if tenant else None
            if sede is None:
                return None
            provider = LabWinProvider(sede.labwin_base_url, sede.labwin_bearer_token)
            return GateTables(
                nomen=await provider.fetch_table("Nomen"),
                obrasoc=await provider.fetch_table("ObraSoc"),
                medicos=await provider.fetch_table("Medicos"),
            )

        async def write_order(
            tenant_slug: str,
            sede_id: str,
            payload: dict,
            tipo_doc: str,
            hclin: str,
            attempts: int,
        ) -> dict:
            """The F3.3 write: build a provider for the chosen sede and create
            the protocol. A retry (`attempts > 0`) verifies first that the
            previous attempt did not already land — no blind retry, since
            POST /Pacientes is non-idempotent (AGENTS.md principle 5). A first attempt
            must not verify: the window would match any unrelated protocol the
            patient already has from today (ADR 0018)."""
            tenant = tenants_by_slug.get(tenant_slug)
            sede = tenant.get_sede(sede_id) if tenant else None
            if sede is None or not sede.labwin_base_url:
                raise RuntimeError(f"no sede {sede_id} with labwin for tenant {tenant_slug}")
            provider = LabWinProvider(sede.labwin_base_url, sede.labwin_bearer_token)
            return await provider.create_order_if_missing(
                payload, tipo_doc, hclin, verify_first=attempts > 0
            )

        inbound = InboundService(
            sessionmaker,
            llm=llm,
            knowledge=knowledge,
            tenants_by_slug=tenants_by_slug,
            extraction=extraction,
            gates_reader=gates_reader,
            write_order=write_order,
            jev=jev,
            # ADR 0016: the "/reset" dev command exists everywhere but prod.
            reset_command_enabled=settings.environment != "production",
            # ADR 0018: where nothing is written, a gate finding is recorded
            # rather than derived. Tied to DRY_RUN so the two can never
            # disagree: gates block exactly when a real write can happen.
            gates_report_only=settings.dry_run,
        )
        app.state.inbound = inbound
        worker = OutboxWorker(sessionmaker, settings, whatsapp, inbound=inbound)
        worker_task = asyncio.create_task(worker.run_forever())
        try:
            yield
        finally:
            worker.stop()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            langfuse = get_langfuse()
            if langfuse is not None:
                # Langfuse batches spans in a background thread; without an
                # explicit shutdown the last traces of a deploy are lost.
                langfuse.shutdown()
            await engine.dispose()

    app = FastAPI(
        title="labo-agent",
        docs_url=None if settings.environment == "production" else "/docs",
        lifespan=lifespan,
    )

    app.include_router(admin_auth_router)
    app.include_router(admin_router)
    # Operator SPA (ADR 0027). Mounted after /admin so the API keeps the prefix.
    mount_admin_ui(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "environment": settings.environment}

    @app.get("/webhook/whatsapp")
    async def verify_webhook(request: Request) -> Response:
        """Meta's subscription handshake: echo hub.challenge when the token matches."""
        params = request.query_params
        if (
            params.get("hub.mode") == "subscribe"
            and params.get("hub.verify_token") == settings.wa_verify_token
            and settings.wa_verify_token
        ):
            return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
        log.warning("webhook.verification_rejected")
        return Response(status_code=403)

    @app.post("/webhook/whatsapp")
    async def receive_webhook(request: Request, background: BackgroundTasks) -> Response:
        raw_body = await request.body()
        if not settings.wa_app_secret:
            # Deployed webhooks are publicly reachable: without a secret we
            # cannot tell Meta's traffic from anyone else's. Only local
            # development is allowed to skip the check.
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
            background.add_task(app.state.inbound.handle, message)
        # Always 200, even for status callbacks we ignore: a non-200 makes Meta
        # retry the whole batch.
        return Response(status_code=200)

    return app


app = create_app()
