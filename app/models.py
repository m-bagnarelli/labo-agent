"""SQLAlchemy ORM models — schema per docs/database.md.

Conventions:
- English table/column names.
- Status/state columns are plain strings validated against the domain
  StrEnums (no native PG enums: adding a state must never require a
  migration).
- All row timestamps are timezone-aware UTC, set by the database.
- relationships use lazy="raise" (explicit selectinload only).
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.domain.conversation import ConversationState
from app.domain.form import FormStatus
from app.domain.order import OrderStatus


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    wa_phone_number_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()

    sedes: Mapped[list["Sede"]] = relationship(back_populates="tenant", lazy="raise")


class Sede(Base):
    __tablename__ = "sedes"
    __table_args__ = (UniqueConstraint("tenant_id", "slug"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    labwin_base_url: Mapped[str] = mapped_column(String(512))
    labwin_bearer_token: Mapped[str | None] = mapped_column(String(255))
    address: Mapped[str] = mapped_column(String(512), default="")
    opening_hours: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _created_at()

    tenant: Mapped[Tenant] = relationship(back_populates="sedes", lazy="raise")


class Operator(Base):
    """A human who logs into the operator SPA. Bound to one tenant.

    Username is unique across the product (login is user + password, no lab
    field). N operators per laboratory are allowed. Passwords are scrypt
    hashes, never stored in tenants.json.
    """

    __tablename__ = "operators"
    __table_args__ = (
        Index("ix_operators_username_lower", text("lower(username)"), unique=True),
        Index("ix_operators_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    username: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(255))
    # operator | admin. Only an admin edits the laboratory's configuration.
    role: Mapped[str] = mapped_column(String(16), server_default="operator", nullable=False)
    created_at: Mapped[datetime] = _created_at()


class CoverageRecord(Base):
    """One insurer the laboratory works with (ADR 0067). Postgres is the
    source of truth; a spreadsheet is only an import. `conditions_text` is
    curated and quoted verbatim to the patient (AGENTS.md principle 4)."""

    __tablename__ = "coverage_entries"
    __table_args__ = (UniqueConstraint("tenant_id", "name_key", name="uq_coverage_tenant_name"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str] = mapped_column(String(255))
    # normalize(name): accent/case-insensitive identity, what the matcher sees.
    name_key: Mapped[str] = mapped_column(String(255))
    acronym: Mapped[str] = mapped_column(String(64), default="")
    conditions_text: Mapped[str] = mapped_column(Text, default="")
    requires_authorization: Mapped[bool] = mapped_column(Boolean, default=False)
    order_validity_days: Mapped[int | None] = mapped_column(Integer)
    accepts_photo_order: Mapped[bool] = mapped_column(Boolean, default=True)
    labwin_code: Mapped[str] = mapped_column(String(32), default="")
    mutual_code: Mapped[str] = mapped_column(String(32), default="")
    # The row's place in the lab's own list (the sheet's order), 0-based.
    position: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class CoverageRevision(Base):
    """Every change to a tenant's coverage list, written in the same
    transaction as the change. `snapshot` is the whole list afterwards, so
    any revision can be restored; the highest id is the current one."""

    __tablename__ = "coverage_revisions"
    __table_args__ = (Index("ix_coverage_revisions_tenant_id", "tenant_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    operator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    # manual | upload | sheet | migration | rollback
    source: Mapped[str] = mapped_column(String(16))
    # {"added": [names], "changed": [names], "removed": [names], "reordered": bool}
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    snapshot: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = _created_at()


class MockNomenRow(Base):
    """A change an admin made to the mock LabWin's nomenclator from the panel
    (ADR 0069): a practice added (`replaces` null), or a correction to one of
    the mock's own rows — its values replace that row, or `hidden` removes
    it. Applied to the Nomen the bot reads only while the tenant's LabWin
    answers as `mock_labwin`; a real LabWin never sees it."""

    __tablename__ = "mock_nomen_rows"
    __table_args__ = (
        Index(
            "uq_mock_nomen_tenant_name",
            "tenant_id",
            "name_key",
            unique=True,
            postgresql_where=text("NOT hidden"),
        ),
        UniqueConstraint("tenant_id", "replaces", name="uq_mock_nomen_tenant_replaces"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    abrev: Mapped[str] = mapped_column(String(16))
    nombre: Mapped[str] = mapped_column(String(255))
    # normalize(nombre): one row per practice name, accents and case aside.
    name_key: Mapped[str] = mapped_column(String(255))
    codigo: Mapped[str] = mapped_column(String(32), default="")
    precio: Mapped[str] = mapped_column(String(32), default="")
    # The mock row this one corrects, as `mock_row_key` (normalized
    # "Abrev|Nombre"); null for a practice the mock does not have.
    replaces: Mapped[str | None] = mapped_column(String(300))
    hidden: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    operator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    created_at: Mapped[datetime] = _created_at()


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("tenant_id", "wa_phone"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    # Nullable until the patient picks a branch.
    sede_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sedes.id"))
    wa_phone: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(32), default=ConversationState.INICIO.value)
    context: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    # When the FSM last moved. Distinct from updated_at, which any inbound
    # message bumps: a patient who keeps writing "hola?" while waiting must not
    # look freshly arrived in the operator queue, which sorts by wait time.
    state_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Bumped by every applied turn; a turn whose snapshot is stale is retried
    # instead of overwriting a newer one (ADR 0061).
    version: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)


class Message(Base):
    """Append-only message log. Content never changes (only `handled_at` is
    set once, ADR 0061); the only delete is the non-prod /reset command
    (ADR 0016), which wipes a whole conversation at once."""

    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
        Index(
            "ix_messages_unhandled_inbound",
            "conversation_id",
            "created_at",
            postgresql_where=text("direction = 'in' AND handled_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    # UNIQUE dedupes Meta webhook retries; outbound messages get theirs after send.
    wa_message_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    direction: Mapped[str] = mapped_column(String(3))  # "in" | "out"
    type: Mapped[str] = mapped_column(String(32))  # text | image | audio | ...
    content: Mapped[str | None] = mapped_column(Text)
    # Who wrote an outbound message: "agent" | "human" (NULL for inbound). Lets
    # the operator panel tell the agent's replies apart from the operator's.
    source: Mapped[str | None] = mapped_column(String(16))
    media_ref: Mapped[str | None] = mapped_column(String(512))  # R2 object key (F2)
    # Inbound only: set when a turn consumed this message. NULL = not yet
    # answered; a burst of NULL rows is one turn (ADR 0061).
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class TurnDebug(Base):
    """Haiku/Jev prompt+response for one inbound text turn (ADR 0039).

    `patient_text` redacts digit runs as `[num]`. Model JSON keeps numeric
    scores. Separate from `messages` because that table is append-only and
    Jev finishes after the inbound row is committed. `/reset` deletes these
    before messages (FK to `messages.id`).
    """

    __tablename__ = "turn_debug"
    __table_args__ = (
        Index("ix_turn_debug_conversation_created", "conversation_id", "created_at"),
        UniqueConstraint("inbound_message_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    inbound_message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id"))
    patient_text: Mapped[str | None] = mapped_column(Text)
    haiku: Mapped[dict] = mapped_column(JSONB, default=dict)
    jev: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    # Inbound message that originated the order. UNIQUE so the durable outbox
    # pipeline can re-run extraction after a crash without duplicating orders
    # (F3.1 — idempotency at the frontier, AGENTS.md principle 5).
    wa_message_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    extraction: Mapped[dict | None] = mapped_column(JSONB)  # raw vision output
    validated_data: Mapped[dict | None] = mapped_column(JSONB)  # post-gates
    status: Mapped[str] = mapped_column(String(16), default=OrderStatus.EXTRACTED.value)
    labwin_numero: Mapped[str | None] = mapped_column(String(32))
    labwin_sucursal: Mapped[str | None] = mapped_column(String(32))
    # Reserved for F4 (payments) — never populated before then.
    payment_status: Mapped[str | None] = mapped_column(String(32))
    invoice_ref: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Request(Base):
    """One study intake (photo path or sin-orden). The durable paper.

    Status mirrors `conversations.state` for the request-status values
    (COLLECTING / EXTRACTING / READY / WRITING / DONE); HUMAN maps to
    `DERIVADO_HUMANO`. Wizard conversation states are gone (ADR 0034).
    """

    __tablename__ = "requests"
    __table_args__ = (
        Index("ix_requests_conversation_id", "conversation_id"),
        Index(
            "ux_requests_one_open",
            "conversation_id",
            unique=True,
            postgresql_where=text("status NOT IN ('DONE', 'NONE', 'HUMAN')"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    status: Mapped[str] = mapped_column(String(32), default=FormStatus.NONE.value)
    kind: Mapped[str | None] = mapped_column(String(32))
    slots: Mapped[dict] = mapped_column(JSONB, default=dict)
    needed: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    # Legacy column (ADR 0034); the tools engine guards with confirmation_hash.
    confirm: Mapped[str] = mapped_column(String(16), default="pending")
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    # Failed validations per field; code derives when a budget is spent.
    attempts: Mapped[dict] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), default=dict, nullable=False
    )
    # Guard for confirm_order: the form the patient saw, and when (ADR 0061).
    confirmation_hash: Mapped[str | None] = mapped_column(String(64))
    summary_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class LabwinWrite(Base):
    """Audit of every write request sent (or dry-run logged) to LabWin."""

    __tablename__ = "labwin_writes"

    id: Mapped[uuid.UUID] = _uuid_pk()
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    sede_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sedes.id"))
    endpoint: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict] = mapped_column(JSONB)
    response: Mapped[dict | None] = mapped_column(JSONB)
    status_code: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))  # started | success | failed | dry_run
    created_at: Mapped[datetime] = _created_at()


class CaseResolution(Base):
    """An operator closed a handed-off case from the panel (ADR 0065).

    Keyed by conversation, not request: a derive from general chat leaves no
    HUMAN request behind. One row per close, so a conversation derived twice
    keeps both. `operator_id` is null when the break-glass bearer closed it.
    `/reset` deletes these before requests and orders (FK).
    """

    __tablename__ = "case_resolutions"
    __table_args__ = (Index("ix_case_resolutions_conversation_id", "conversation_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    request_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("requests.id"))
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    operator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    outcome: Mapped[str] = mapped_column(String(32))  # app.domain.resolution.CaseOutcome
    protocol: Mapped[str | None] = mapped_column(String(32))
    from_state: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = _created_at()


class OutboxItem(Base):
    """Effect queue. Rows are enqueued in the same transaction as the state
    change that originates them; claimed with FOR UPDATE SKIP LOCKED and held
    by a lease (`processing` until `locked_until`) while they run."""

    __tablename__ = "outbox"
    __table_args__ = (
        Index("ix_outbox_pending", "status", "next_retry_at"),
        Index("ix_outbox_conversation_id", "conversation_id"),
        # One pending turn per conversation: a burst refreshes it (ADR 0061).
        Index(
            "ux_outbox_one_pending_turn",
            "conversation_id",
            unique=True,
            postgresql_where=text("type = 'conversation_turn' AND status = 'pending'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(32))  # conversation_turn | wa_send_text | ...
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversations.id"))
    payload: Mapped[dict] = mapped_column(JSONB)
    # pending | processing | done | failed
    status: Mapped[str] = mapped_column(String(16), default="pending")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
