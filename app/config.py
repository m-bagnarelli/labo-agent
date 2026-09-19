"""Application settings loaded from environment variables (and .env locally).

Secrets never live in code. DRY_RUN defaults to true: external writes
(LabWin, and later payments) are logged but not executed unless explicitly
enabled (AGENTS.md principle 7).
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
    dry_run: bool = True

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/labo_agent"

    # Meta WhatsApp Business Cloud API
    wa_verify_token: str = ""  # token echoed back on webhook verification (GET)
    wa_app_secret: str = ""  # used to validate X-Hub-Signature-256
    wa_access_token: str = ""
    wa_phone_number_id: str = ""
    wa_api_version: str = "v21.0"

    # Anthropic (LLM) — Haiku for conversation per the closed stack decision.
    anthropic_api_key: str = ""
    llm_model: str = "claude-haiku-4-5"
    llm_max_tokens: int = 1024
    # A degenerate generation can otherwise burn the SDK's 10-minute default
    # while a patient waits; one retry fits inside a sane WhatsApp latency.
    llm_timeout_seconds: float = 25.0

    # Vision extraction (F2) — Sonnet reads order photos into structured JSON.
    # Separate budget: image payloads are slower and the output is larger.
    # Generous timeout as a safety net for photos that slip past the
    # pre-processing downscale (images are normalized before vision, so the
    # common case is fast; 120s only fires on pathological inputs).
    vision_model: str = "claude-sonnet-4-5"
    vision_max_tokens: int = 2048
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

    # Google Sheets knowledge bases (coverage + studies). The service account
    # JSON can come inline (Railway-friendly) or as a file path (local dev).
    google_service_account_json: str = ""
    google_service_account_json_path: Path | None = None
    coverage_sheet_id: str = ""
    # Studies: real sheet still unmigrated (assumption #3). Until it exists,
    # a local CSV in the final column format serves as the knowledge base;
    # setting STUDIES_SHEET_ID switches to Sheets with no code change.
    studies_sheet_id: str = ""
    studies_file_path: Path = Path("data/studies_mock.csv")
    knowledge_cache_ttl_seconds: int = 300

    # TypeSafe Jev (System One) — increment 0, shadow mode only (docs/adr/
    # 0029-jev-shadow-and-order-negation-veto.md). Direct HTTP, no SDK
    # dependency, never `langchain_typesafe`. An empty key disables the
    # shadow call outright; JEV_SHADOW_ENABLED lets staging turn it off
    # without unsetting the key. Never affects the reply or the FSM.
    typesafe_api_key: str = ""
    typesafe_base_url: str = "https://api.typesafe.ai"
    jev_shadow_enabled: bool | None = None

    def jev_shadow_active(self) -> bool:
        """Whether the shadow call should run this boot: the key must be
        present, and JEV_SHADOW_ENABLED (default true once the key is set)
        must not be explicitly false."""
        if not self.typesafe_api_key:
            return False
        return True if self.jev_shadow_enabled is None else self.jev_shadow_enabled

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

    def load_tenants(self) -> list[Tenant]:
        """Load the tenant/sede hierarchy from the configured JSON file."""
        raw = json.loads(self.tenants_config_path.read_text(encoding="utf-8"))
        return [Tenant.model_validate(item) for item in raw]


@lru_cache
def get_settings() -> Settings:
    return Settings()
