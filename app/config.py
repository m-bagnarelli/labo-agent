"""Application settings loaded from environment variables (and .env locally).

Secrets never live in code. Nothing here decides whether a laboratory is written
to: that is per-tenant configuration (`has_labwin_api`, ADR 0100) plus the
`writes_paused` brake below (ADR 0101).
"""

import json
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.tenant import Tenant


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: str = "local"  # local | staging | production
    # The emergency brake (ADR 0101): a paused laboratory performs no external
    # write at all. It suppresses the write only — never validation, and never a
    # patient told their order was registered. `writes_paused` stops every
    # laboratory; `writes_paused_tenants` names specific slugs, so one laboratory
    # can be stopped while the others keep working. Both are environment variables
    # on purpose: a brake that needs a commit and a deploy is not a brake.
    writes_paused: bool = False
    writes_paused_tenants: str = ""

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/labo_agent"

    # Meta WhatsApp Business Cloud API
    wa_verify_token: str = ""  # token echoed back on webhook verification (GET)
    wa_app_secret: str = ""  # used to validate X-Hub-Signature-256
    wa_access_token: str = ""
    wa_api_version: str = "v21.0"

    # Anthropic: the desk model converses with tools, one step per call
    # (ADR 0061). Adaptive thinking is on by default on Sonnet 5; effort
    # trades depth for latency and is tuned against the golden set.
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-5"
    llm_max_tokens: int = 4096
    llm_effort: str = "low"
    # One step's budget; a turn is at most `desk_max_steps` steps.
    llm_timeout_seconds: float = 45.0
    desk_max_steps: int = 4
    # Messages of history sent each turn (patient, lab and operator).
    desk_history_limit: int = 60

    # Vision extraction (F2) — Sonnet reads order photos into structured JSON.
    # Sonnet 5 at low effort (ADR 0076): it reads checklists and run-on text
    # better than 4.5 at the same cost and about half the latency; the default
    # effort thinks ~4x longer and read no better. Output stays under ~600
    # tokens at low effort; the budget leaves room for a longer think.
    # Generous timeout as a safety net for photos that slip past the
    # pre-processing downscale (images are normalized before vision, so the
    # common case is fast; 120s only fires on pathological inputs).
    vision_model: str = "claude-sonnet-5"
    vision_effort: str = "low"
    vision_max_tokens: int = 4096
    vision_timeout_seconds: float = 120.0

    # Object storage for order photos (S3-compatible). Railway bucket in
    # deployed environments; any S3-compatible endpoint works (e.g. Cloudflare
    # R2), so nothing here is Railway-specific (ADR 0009). Empty endpoint =
    # media pipeline disabled.
    s3_endpoint: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"

    # Observability
    sentry_dsn: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    # Langfuse docs/CLI call this LANGFUSE_BASE_URL; accept both spellings.
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com",
        validation_alias=AliasChoices("LANGFUSE_HOST", "LANGFUSE_BASE_URL"),
    )

    # Slack: team notifications (ADR 0086). A bot token, not a webhook, so a
    # report's transcript can go in its thread. Not gated by DRY_RUN — it is
    # internal, not a write to a laboratory; empty token or channel = off.
    slack_bot_token: str = ""
    slack_reports_channel: str = ""  # channel id (C…), not the #name
    # Failure alerts for the developers (ADR 0095): dead letters, a failed
    # LabWin write, WhatsApp refusing a text, a stuck queue. Same bot; empty = off.
    slack_alerts_channel: str = ""  # channel id (C…), not the #name
    # Where operators open the console, for links in Slack messages
    # (e.g. https://staging.example.com/admin-ui/). Empty = no link.
    admin_ui_public_url: str = ""

    # Georef: the Argentine state's address API, to locate home-visit
    # addresses (ADR 0107). Public, no key.
    georef_url: str = "https://apis.datos.gob.ar/georef/api"
    georef_timeout_seconds: float = 6.0

    # Google Sheets: imports by link from the panel. Coverage itself lives in
    # Postgres (ADR 0067); COVERAGE_SHEET_ID is the default source of
    # `scripts.import_coverage`. The service account JSON can come inline
    # (Railway-friendly) or as a file path (local dev).
    google_service_account_json: str = ""
    google_service_account_json_path: Path | None = None
    coverage_sheet_id: str = ""
    knowledge_cache_ttl_seconds: int = 300

    # /admin/* : bearer token still accepted as a superuser (scripts; sees every
    # tenant). SPA login is operators in Postgres (ADR 0028). These two seed
    # the demo operator onto LAB DEMO during `seed_tenants`. Empty = skip seed.
    admin_api_token: str = ""
    admin_ui_username: str = ""
    admin_ui_password: str = ""

    # Tenant hierarchy config: JSON file with a list of tenants (see tenants.example.json)
    tenants_config_path: Path = Path("tenants.json")

    # Outbox worker tuning
    outbox_poll_interval_seconds: float = 1.0
    outbox_max_attempts: int = 5
    # Items running at once; each holds a lease this long (ADR 0061). It must
    # outlast the slowest live run, or a second worker claims the item and runs
    # it again. The SDK retries each model call once (`LLMProvider`), so:
    # - a turn: DESK_MAX_STEPS x LLM_TIMEOUT x 2 = 4 x 45 x 2 = 360 s;
    # - a photo: 2 parse attempts x VISION_TIMEOUT x 2 = 2 x 120 x 2 = 480 s,
    #   plus the download (15 + 30 s), the bucket upload and SDK backoff.
    # The photo is the worst case; 600 s covers it. The cost: an item whose
    # worker died (a deploy) waits this long before another worker runs it.
    # Raising a timeout or the step count means raising this too.
    outbox_concurrency: int = 8
    outbox_lease_seconds: float = 600.0
    # How often requests idle past CASE_IDLE are closed as abandoned (ADR 0090).
    case_sweep_interval_seconds: float = 300.0
    # The queue watch (ADR 0095): how often it looks, and how late a due item
    # must be before Slack hears that the queue is stuck.
    queue_watch_interval_seconds: float = 120.0
    queue_stuck_minutes: float = 10.0
    # A burst is one turn: each message pushes the turn by the debounce, never
    # past max_wait after the first message.
    turn_debounce_seconds: float = 2.0
    turn_max_wait_seconds: float = 8.0
    # A message that lands while a turn runs supersedes it, while the turn's
    # first message is younger than this (ADR 0099). 0 turns it off.
    turn_supersede_seconds: float = 20.0

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        """Force the asyncpg driver onto a plain Postgres URL.

        Railway's own `DATABASE_URL` is `postgresql://…` (some tools still emit
        `postgres://`), while the engine and Alembic both need
        `postgresql+asyncpg://`. Normalising here is what lets the deployed
        variable be a reference (`${{Postgres.DATABASE_URL}}`) instead of a
        hand-copied string with the password baked in — one that silently
        breaks the day Railway rotates it. Idempotent: a URL that already names
        a driver is left alone.
        """
        scheme, separator, rest = value.partition("://")
        if separator and scheme in ("postgres", "postgresql"):
            return f"postgresql+asyncpg://{rest}"
        return value

    def load_google_service_account_info(self) -> dict | None:
        """Parsed service-account credentials, or None when not configured.
        Inline JSON wins over the file path."""
        if self.google_service_account_json:
            return json.loads(self.google_service_account_json)
        if self.google_service_account_json_path:
            return json.loads(self.google_service_account_json_path.read_text(encoding="utf-8"))
        return None

    def s3_configured(self) -> bool:
        """Whether the media bucket is fully configured (all four values)."""
        return bool(
            self.s3_endpoint
            and self.s3_bucket
            and self.s3_access_key_id
            and self.s3_secret_access_key
        )

    def slack_configured(self) -> bool:
        """Whether reports can reach Slack (token and reports channel)."""
        return bool(self.slack_bot_token and self.slack_reports_channel)

    def slack_alerts_configured(self) -> bool:
        """Whether failure alerts can reach Slack (token and alerts channel)."""
        return bool(self.slack_bot_token and self.slack_alerts_channel)

    def load_tenants(self) -> list[Tenant]:
        """Load the tenant/sede hierarchy from the configured JSON file."""
        raw = json.loads(self.tenants_config_path.read_text(encoding="utf-8"))
        return [Tenant.model_validate(item) for item in raw]

    def writes_paused_for(self, tenant_slug: str) -> bool:
        """Whether no write goes out for this laboratory (ADR 0101). The global
        brake wins; the per-laboratory list holds slugs, spaces and empty items
        tolerated because an operator types it during an incident."""
        if self.writes_paused:
            return True
        named = {item.strip() for item in self.writes_paused_tenants.split(",")}
        return tenant_slug in named - {""}


@lru_cache
def get_settings() -> Settings:
    return Settings()
