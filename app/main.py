"""ASGI composition root: health, WhatsApp webhook, operator SPA, in-process outbox.

This module does not talk to the patient or to LabWin. It builds providers,
starts ``InboundService`` and ``OutboxWorker``, and exposes HTTP.

The webhook returns 200 immediately and runs ``inbound.handle`` as a FastAPI
background task. Meta retries slow or non-200 responses; retries are safe
because inbound dedupes on ``wa_message_id``.

The outbox worker is an asyncio task in this same process
(docs/adr/0003-outbox-worker-in-api-process.md).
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
from app.services.inbound import InboundService, assert_acts_declared
from app.workers.outbox import OutboxWorker

log = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app: observability, FSM boot gate, routes, lifespan.

    Pass ``settings`` to override env (tests, scripts). Default is
    ``get_settings()``. Refuses to boot if inbound acts and the FSM table
    disagree (ADR 0017 / 0034). Production hides ``/docs``.
    """
    settings = settings or get_settings()
    configure_observability(settings)
    assert_acts_declared()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Wire providers, start the outbox worker, tear down on exit.

        Optional deps (S3, coverage sheet, Jev) stay ``None`` when
        unconfigured; inbound skips that path instead of failing at first
        use. ``app.state`` is how ``/admin`` reaches the same objects.
        """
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
        # Vision needs a bucket to persist the photo; no S3 → no extraction.
        extraction = (
            ExtractionService(whatsapp=whatsapp, storage=storage, llm=llm)
            if storage is not None
            else None
        )
        # Jev paused unless JEV_SHADOW_ENABLED=true (ADR 0029 code remains).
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
        # Boot snapshot: a missing token otherwise shows up as failed outbox
        # items minutes later.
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
        app.state.sessionmaker = sessionmaker
        app.state.storage = storage
        app.state.llm = llm
        app.state.knowledge = knowledge
        tenants_by_slug = {t.id: t for t in settings.load_tenants()}

        async def gates_reader(tenant_slug: str) -> GateTables | None:
            """Load Nomen / ObraSoc / Medicos from any sede of the tenant.

            Codes are identical across sedes (client-confirmed). Returns
            ``None`` when the tenant has no reachable LabWin: the flow
            derives rather than writing unvalidated.
            """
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
            """Create the protocol on the chosen sede.

            Retries (``attempts > 0``) verify the previous attempt did not
            already land — ``POST /Pacientes`` is not idempotent. The first
            attempt must not verify: that window would match any unrelated
            protocol the patient already has today (ADR 0018).
            """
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
            whatsapp=whatsapp,
            reset_command_enabled=settings.environment != "production",  # ADR 0016
            # ADR 0018: gates block exactly when a real write can happen.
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
                # Spans batch on a background thread; skip this and a deploy
                # loses its last traces.
                langfuse.shutdown()
            await engine.dispose()

    app = FastAPI(
        title="labo-agent",
        docs_url=None if settings.environment == "production" else "/docs",
        lifespan=lifespan,
    )

    app.include_router(admin_auth_router)
    app.include_router(admin_router)
    # After /admin so the API keeps the prefix (ADR 0027).
    mount_admin_ui(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Liveness for Railway / load balancers. Does not check Postgres or Meta."""
        return {"status": "ok", "environment": settings.environment}

    @app.get("/webhook/whatsapp")
    async def verify_webhook(request: Request) -> Response:
        """Meta subscription handshake: echo ``hub.challenge`` when the token matches."""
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
        """Accept a Meta callback: verify signature, enqueue inbound, return 200.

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
            background.add_task(app.state.inbound.handle, message)
        return Response(status_code=200)

    return app


app = create_app()
