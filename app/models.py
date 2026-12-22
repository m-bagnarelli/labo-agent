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
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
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
    created_at: Mapped[datetime] = _created_at()

    sedes: Mapped[list["Sede"]] = relationship(back_populates="tenant", lazy="raise")


class Sede(Base):
    __tablename__ = "sedes"
    __table_args__ = (UniqueConstraint("tenant_id", "slug"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    address: Mapped[str] = mapped_column(String(512), default="")
    opening_hours: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _created_at()

    tenant: Mapped[Tenant] = relationship(back_populates="sedes", lazy="raise")


class WhatsAppNumber(Base):
    """A WhatsApp number we serve (ADR 0089). It belongs to one laboratory at
    a time, optionally to one of its sedes; a staging number is lent from one
    laboratory to another by moving it in the tenants config. Synced from that
    config by ``seed_tenants``: a number the config no longer lists keeps its
    row (conversations point at it) with ``tenant_id`` null, and inbound
    messages on it are ignored."""

    __tablename__ = "whatsapp_numbers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    # Meta's id for the number: what webhooks carry and what we send from.
    phone_number_id: Mapped[str] = mapped_column(String(64), unique=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id"))
    # A sede line; null is the laboratory's central line.
    sede_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sedes.id"))
    # The WhatsApp Business account holding the number (templates live there).
    waba_id: Mapped[str | None] = mapped_column(String(64))
    display_phone: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _created_at()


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
    # The login. Never changes: the session cookie carries it (ADR 0028).
    username: Mapped[str] = mapped_column(String(64))
    # What the panel shows for this person («Tomada por Ana», ADR 0085).
    display_name: Mapped[str] = mapped_column(String(128))
    password_hash: Mapped[str] = mapped_column(String(255))
    # operator | admin. Only an admin edits the laboratory's configuration.
    role: Mapped[str] = mapped_column(String(16), server_default="operator", nullable=False)
    # Set by an admin-issued temporary password: the console stays closed
    # until the operator picks their own (ADR 0085).
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, server_default="false", nullable=False
    )
    # Deactivated accounts cannot log in; the row stays for what points at it.
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class LoginAttempt(Base):
    """One panel login try, for the throttle (ADR 0087). Pruned after a day."""

    __tablename__ = "login_attempts"
    __table_args__ = (
        Index("ix_login_attempts_user_ip", "username_key", "ip", "created_at"),
        Index("ix_login_attempts_ip", "ip", "created_at"),
        Index("ix_login_attempts_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # The username as typed, case-folded: unknown names count too.
    username_key: Mapped[str] = mapped_column(String(64))
    ip: Mapped[str] = mapped_column(String(64))
    succeeded: Mapped[bool] = mapped_column(Boolean)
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
    # [{"concept": str, "amount": int}]: what the patient pays per order on
    # top of the studies (ADR 0106).
    order_charges: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    patient_notice: Mapped[str] = mapped_column(Text, default="", server_default="")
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


class PracticeRecord(Base):
    """One practice of the laboratory's LabWin nomenclator, imported from
    LabWin's own export (ADR 0071). Holds what LabWin's API does not give:
    which weekdays the practice is done and how many working days the result
    takes. The catalog is also the Nomen the bot matches against (ADR 0109)."""

    __tablename__ = "practice_catalog"
    __table_args__ = (UniqueConstraint("tenant_id", "abrev", name="uq_practice_tenant_abrev"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    # As LabWin writes it: case tells APB from APb.
    abrev: Mapped[str] = mapped_column(String(32))
    nombre: Mapped[str] = mapped_column(String(255))
    # normalize(nombre), for search.
    name_key: Mapped[str] = mapped_column(String(255))
    # Weekdays the practice is done, 0 = Monday … 6 = Sunday.
    realization_days: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
    # Working days until the result; 0 = not known.
    turnaround_days: Mapped[int] = mapped_column(Integer, default=0)
    # The laboratory does not do it (PPD, ADR 0103): never loaded, the bot
    # says so. Set in the panel; a re-import keeps it.
    not_done: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # The row's place in the imported file, 0-based.
    position: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PracticeAlias(Base):
    """«Usar siempre esta»: a study as an order or a patient names it, resolved
    once by an operator to its Nomen practices — one, or several like
    «UROCULTIVO» → RDC + TIP + ATB (ADR 0073/0079). Matched before any other
    rule, in every environment, while all its abbreviations are in Nomen."""

    __tablename__ = "practice_aliases"
    __table_args__ = (UniqueConstraint("tenant_id", "name_key", name="uq_practice_alias_name"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    # The text as written, for the panel.
    written: Mapped[str] = mapped_column(String(255))
    # alias_key(written): what the matcher compares (ADR 0079 amendment).
    name_key: Mapped[str] = mapped_column(String(255))
    # [{"abrev", "nombre"}]: each abbreviation exactly as in Nomen (case tells
    # APB from APb), with its Nomen name when chosen, for the panel.
    practices: Mapped[list] = mapped_column(JSONB)
    # [abrev]: the study only means these practices when the same order also
    # asks for one of these (TG → TGL next to a lipid profile, ADR 0091).
    # Null: always.
    requires_any: Mapped[list | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    operator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    # Who last wrote it (ADR 0098): file (`scripts.seed_practice_aliases`) |
    # panel (an operator, from «Configuración» or the dossier). The script
    # updates only `file` rows: what a person did is never undone by a reload.
    origin: Mapped[str] = mapped_column(String(8), default="file", server_default="file")
    # Removed from the panel: kept so a reload of the file does not bring it
    # back; the bot and the panel skip it. Remembering it again clears it.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class PracticePrice(Base):
    """The laboratory's particular price for one study (ADR 0096): a single
    practice, or a study the price list charges as several («UROCULTIVO» =
    RDC + TIP + ATB). Loaded from the laboratory's list by
    `scripts.seed_practice_prices`, which replaces the whole list; the bot
    quotes it verbatim and only for the exact set of practices.

    The table holds the whole list (ADR 0097): a study whose practices the
    laboratory has not confirmed yet is a row with no abbreviations, shown
    in the panel and never quoted."""

    __tablename__ = "practice_prices"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name_key", name="uq_practice_price_tenant_name"),
        Index(
            "uq_practice_price_tenant_key",
            "tenant_id",
            "practices_key",
            unique=True,
            postgresql_where=text("practices_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    # The study as the price list writes it, for the panel and the audit.
    written: Mapped[str] = mapped_column(String(255))
    # normalize(written): the row's identity from one list to the next.
    name_key: Mapped[str] = mapped_column(String(255))
    # Each abbreviation exactly as in Nomen, in the list's order; empty while
    # the laboratory has not confirmed the study's practices.
    abbreviations: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    # The abbreviations sorted and joined by «+»: what a lookup compares.
    # None while the study has no practices.
    practices_key: Mapped[str | None] = mapped_column(String(255))
    # Whole pesos; the list has no cents.
    amount: Mapped[int] = mapped_column(Integer)
    # The date the list is valid from, as the laboratory dated it.
    valid_from: Mapped[date] = mapped_column(Date)
    # The file it was loaded from.
    source: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = _created_at()


class StudyPreparation(Base):
    """How to come prepared for a study, as the laboratory writes it (ADR
    0108): a title, the text quoted verbatim, and the practices it applies to.
    Edited in «Configuración → Preparaciones». One practice belongs to at most
    one preparation (checked under the tenant's lock: two texts for one study
    would contradict each other); with no practices it is pending and never
    sent."""

    __tablename__ = "study_preparations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "title_key", name="uq_study_preparation_tenant_title"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    # As the laboratory names it: «PSA», «Orina de 24 horas».
    title: Mapped[str] = mapped_column(String(120))
    # normalize(title): the row's identity.
    title_key: Mapped[str] = mapped_column(String(120))
    # Quoted to the patient as written (principle 4).
    body: Mapped[str] = mapped_column(Text)
    # Each abbreviation exactly as in the catalog; empty = pending.
    abbreviations: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Conversation(Base):
    __tablename__ = "conversations"
    # One conversation per laboratory, number and patient (ADR 0089). The
    # laboratory is part of the key so a staging number lent to another
    # laboratory starts fresh conversations there; null numbers (rows from
    # before numbers, tests) are not distinct.
    __table_args__ = (
        Index(
            "uq_conversations_tenant_number_phone",
            "tenant_id",
            "whatsapp_number_id",
            "wa_phone",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    # The number the patient wrote to; every reply leaves from it.
    whatsapp_number_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("whatsapp_numbers.id"))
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
    # Where the current case begins (ADR 0090): the first patient message after
    # `CASE_IDLE` without one. The agent reads, and the dossier shows, only from here.
    case_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # The operator who took the conversation (CONTROLADO_POR_HUMANO only):
    # only they write, give it back or finalize it. Null otherwise, and for
    # conversations taken before ADR 0085. Cleared by `set_state`.
    controlled_by_operator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))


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
    type: Mapped[str] = mapped_column(String(32))  # text | image | pdf | audio | document | ...
    content: Mapped[str | None] = mapped_column(Text)
    # Who wrote an outbound message: "agent" | "human" (NULL for inbound). Lets
    # the operator panel tell the agent's replies apart from the operator's.
    source: Mapped[str | None] = mapped_column(String(16))
    # Which operator wrote a `human` message (ADR 0085); null for inbound,
    # the agent, and human messages from before it was recorded.
    operator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    media_ref: Mapped[str | None] = mapped_column(String(512))  # R2 object key (F2)
    # Inbound taps only: the WhatsApp id of the message whose button or list
    # was tapped (ADR 0078).
    reply_to_wa_id: Mapped[str | None] = mapped_column(String(128))
    # Inbound only: set when a turn consumed this message. NULL = not yet
    # answered; a burst of NULL rows is one turn (ADR 0061).
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class TurnDebug(Base):
    """The agent's record of one inbound turn, for the operator dossier.

    Tools engine (ADR 0061): `haiku` holds the masked tool transcript and
    reply; the photo outcome turn is appended under `followups`. Rows from
    before ADR 0061 keep the old Haiku/Jev shape (ADR 0039) and still render.
    `patient_text` redacts digit runs as `[num]`. Separate from `messages`
    because that table is append-only. `/reset` deletes these before
    messages (FK to `messages.id`).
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
    # The queue's and the dossier's latest order per conversation.
    __table_args__ = (Index("ix_orders_conversation_created", "conversation_id", "created_at"),)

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
    (COLLECTING / EXTRACTING / WRITING / DONE; READY is legacy); HUMAN maps to
    `DERIVADO_HUMANO`. Wizard conversation states are gone (ADR 0034).
    """

    __tablename__ = "requests"
    __table_args__ = (
        Index("ix_requests_conversation_id", "conversation_id"),
        Index(
            "ux_requests_one_open",
            "conversation_id",
            unique=True,
            postgresql_where=text("status NOT IN ('DONE', 'NONE', 'HUMAN', 'ABANDONED')"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    status: Mapped[str] = mapped_column(String(32), default=FormStatus.NONE.value)
    kind: Mapped[str | None] = mapped_column(String(32))
    slots: Mapped[dict] = mapped_column(JSONB, default=dict)
    needed: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    # Legacy column (ADR 0034): "yes" once the request is closing or closed.
    confirm: Mapped[str] = mapped_column(String(16), default="pending")
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    # Failed validations per field; code derives when a budget is spent.
    attempts: Mapped[dict] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), default=dict, nullable=False
    )
    # Legacy (ADR 0061): the summary the patient confirmed, and when. No longer
    # written since the summary step was removed (ADR 0109); kept for old rows.
    confirmation_hash: Mapped[str | None] = mapped_column(String(64))
    summary_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Agenda(Base):
    """When a laboratory offers bookable slots (ADR 0107). `hours` holds the
    weekly rows as `AgendaHours` dicts; a home-visit agenda also holds
    `home_visit` (`HomeVisit`: origin, distance bands, exempt insurers).
    Validated by `app.domain.agenda`; edited in «Configuración → Agendas».
    At most one active home-visit agenda per laboratory: the bot never has
    to pick one."""

    __tablename__ = "agendas"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_agenda_tenant_name"),
        Index(
            "uq_agenda_one_active_home_visit",
            "tenant_id",
            unique=True,
            postgresql_where=text("kind = 'home_visit' AND active"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str] = mapped_column(String(120))
    # AgendaKind value.
    kind: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    slot_minutes: Mapped[int] = mapped_column(Integer)
    # The earliest slot is this many days after today, whatever the hour.
    notice_days: Mapped[int] = mapped_column(Integer, default=0)
    window_days: Mapped[int] = mapped_column(Integer)
    hours: Mapped[list] = mapped_column(JSONB, default=list)
    # Quoted verbatim to the patient (AGENTS.md principle 4).
    patient_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    home_visit: Mapped[dict | None] = mapped_column(JSONB)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class AgendaBooking(Base):
    """One slot booked for one request (ADR 0107). The booking keeps its own
    copy of what the patient was promised — the slot as absolute times and,
    for a home visit, the address, km and price in `details` — so a later
    change to the agenda's hours or bands never changes it. An agenda with
    bookings is deactivated, never deleted."""

    __tablename__ = "agenda_bookings"
    __table_args__ = (
        Index(
            "ix_agenda_bookings_slot",
            "agenda_id",
            "starts_at",
            postgresql_where=text("status = 'booked'"),
        ),
        Index(
            "uq_agenda_booking_one_per_request",
            "request_id",
            unique=True,
            postgresql_where=text("status = 'booked'"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    agenda_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agendas.id", ondelete="RESTRICT"))
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("requests.id"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversations.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # booked | cancelled
    status: Mapped[str] = mapped_column(String(16), default="booked")
    # Home visit: {"place": Place, "floor_apartment", "directions", "km",
    # "amount", "exempt"}; empty for other kinds.
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class LabwinWrite(Base):
    """Audit of every write request sent (or dry-run logged) to LabWin."""

    __tablename__ = "labwin_writes"
    # The queue's and the dossier's latest write per order.
    __table_args__ = (Index("ix_labwin_writes_order_created", "order_id", "created_at"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    sede_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sedes.id"))
    endpoint: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict] = mapped_column(JSONB)
    response: Mapped[dict | None] = mapped_column(JSONB)
    status_code: Mapped[int | None] = mapped_column(Integer)
    # `preingreso`: queued for the sede's LabWin TXT, nothing written (ADR 0100/0109).
    # started | success | failed | paused | dry_run are history: rows from the
    # LabWin API path, removed by ADR 0109.
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = _created_at()


class LabwinExport(Base):
    """One InterChg TXT an operator generated for a sede (ADR 0109). The file
    lives in the bucket under `object_key`; its orders are the items that
    point here."""

    __tablename__ = "labwin_exports"
    __table_args__ = (Index("ix_labwin_exports_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    sede_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sedes.id"))
    object_key: Mapped[str] = mapped_column(String(512))
    filename: Mapped[str] = mapped_column(String(255))
    order_count: Mapped[int] = mapped_column(Integer)
    # Who pressed «Generar archivo»: an operator's username, or the token.
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = _created_at()


class LabwinExportItem(Base):
    """A confirmed order on its way to the TXT (ADR 0109): `pending` until an
    export takes it, `held` with the reason while a LabWin code is missing,
    `exported` with its protocol once it is in a file. One row per order, so
    an order is never exported twice; the number is unique per sede."""

    __tablename__ = "labwin_export_items"
    __table_args__ = (
        UniqueConstraint("order_id"),
        UniqueConstraint("sede_id", "sucursal", "numero"),
        Index("ix_labwin_export_items_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    sede_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sedes.id"))
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("requests.id"))
    # pending | held | exported
    status: Mapped[str] = mapped_column(String(16), default="pending")
    held_reasons: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    export_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("labwin_exports.id"))
    numero: Mapped[int | None] = mapped_column(Integer)
    sucursal: Mapped[int | None] = mapped_column(Integer)
    queued_at: Mapped[datetime] = _created_at()
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The operator's review (ADR 0111), apart from `status`: pending | approved |
    # rejected. A correction adds to `corrections` (what the patient and the
    # order said stays as it was), raises `version` and asks for approval again.
    review: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    corrections: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    reviewed_by: Mapped[str | None] = mapped_column(String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)


class LabwinProtocolCounter(Base):
    """The next protocol number we give a sede's orders in one sucursal (ADR
    0109), advanced with `UPDATE … RETURNING` inside the export's transaction.
    Per sucursal: switching numbering never continues another range."""

    __tablename__ = "labwin_protocol_counters"

    sede_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sedes.id"), primary_key=True)
    sucursal: Mapped[int] = mapped_column(Integer, primary_key=True)
    next_numero: Mapped[int] = mapped_column(Integer)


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


class AgentReport(Base):
    """An operator flagged something the agent got wrong (ADR 0086).

    `snapshot` is the conversation as it stood at the click: state, form,
    messages and the agent's turn records. The conversation keeps moving, and
    `/reset` wipes it; the report keeps its own copy and survives the reset
    (no FK to messages, requests, orders or turn_debug). `slack_ts` is the
    Slack message once posted, so a retried delivery never posts it twice.
    `operator_id` is null when the break-glass bearer reported.
    """

    __tablename__ = "agent_reports"
    __table_args__ = (
        Index("ix_agent_reports_tenant_created", "tenant_id", "created_at"),
        Index("ix_agent_reports_conversation_id", "conversation_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    operator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operators.id"))
    note: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    slack_ts: Mapped[str | None] = mapped_column(String(32))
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
