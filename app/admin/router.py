"""Endpoints for the operator panel: list conversations, view a
conversation's history, take control, write as a human, return control,
finalize a handed-off case (ADR 0065), report the agent to the team (ADR 0086).

The in-house SPA (``/admin-ui/``, ADR 0027) is the operator client. Cookie
sessions are operators from the ``operators`` table, scoped to one tenant
(ADR 0028). ``Authorization: Bearer ADMIN_API_TOKEN`` remains a superuser
for scripts and sees every laboratory. The SPA never holds that token.

Auth is fail-closed like the webhook's app-secret check in F0: an unconfigured
``ADMIN_API_TOKEN`` rejects every protected request rather than allowing an
open admin surface. Login is fail-closed when the token is missing or the
username is not an operator row. Every business rule (valid FSM transitions,
the advisory lock, the outbox contract) is enforced by the existing
`app.services.handoff` helpers and repositories — this router only adapts
HTTP to them, no logic is duplicated here.
"""

import hashlib
import hmac
import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.admin.dossier import DossierOut, build_dossier
from app.admin.passwords import hash_password, verify_password
from app.admin.session import (
    COOKIE_NAME,
    COOKIE_PATH,
    SESSION_TTL_SECONDS,
    mint_session,
    read_claims,
    verify_session,
)
from app.domain.conversation import CROSS_CUTTING_STATES, ConversationState
from app.domain.resolution import PROTOCOL_MAX_LENGTH, CaseOutcome
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, Message, Operator, Sede, Tenant
from app.providers.storage import StorageError, media_key_candidates
from app.repositories.conversations import ConversationRepository
from app.repositories.login_attempts import LoginAttemptRepository
from app.repositories.messages import MessageRepository
from app.repositories.operators import OperatorRepository
from app.repositories.requests import to_form
from app.services import agent_reports
from app.services.handoff import (
    InvalidResolution,
    InvalidTransition,
    enqueue_reply,
    finalize_case,
    return_control,
    take_control,
)
from app.services.practice_resolution import pending_practices

log = structlog.get_logger(__name__)

# Short on purpose: the URL is minted per panel render, and a leaked one
# should stop working quickly.
MEDIA_URL_TTL_SECONDS = 300

# Timing stand-in when the username is unknown so a miss still runs scrypt.
_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("not-an-operator")
    return _DUMMY_HASH


@dataclass(frozen=True)
class AdminPrincipal:
    """Who is calling ``/admin/*``. ``tenant_id`` is None for the bearer superuser."""

    tenant_id: uuid.UUID | None
    username: str | None = None
    # The operator row behind a cookie session; None for the bearer.
    operator_id: uuid.UUID | None = None
    # operator | admin (ADR 0067); None for the bearer.
    role: str | None = None
    # What the panel shows for this person (ADR 0085); None for the bearer.
    display_name: str | None = None
    # An admin-issued temporary password: only the session and the profile
    # answer until the operator picks their own (ADR 0085).
    must_change_password: bool = False


def _patient_name(extraction: dict | None) -> str | None:
    """Patient name off an order extraction, for the queue row.

    The queue falls back to the phone number when this is None, so an
    extraction that failed or has not run yet simply reads as unnamed.
    """
    if not isinstance(extraction, dict):
        return None
    name = extraction.get("patient_full_name")
    return name.strip() if isinstance(name, str) and name.strip() else None


def _secrets_match(provided: str, expected: str) -> bool:
    """Length-independent compare. Empty expected is never a match."""
    if not expected:
        return False
    left = hashlib.sha256(provided.encode("utf-8")).digest()
    right = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def _bearer_ok(request: Request, token: str) -> bool:
    scheme, _, provided = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not provided:
        return False
    return _secrets_match(provided, token)


async def _cookie_principal(request: Request, *, secret: str) -> AdminPrincipal | None:
    value = request.cookies.get(COOKIE_NAME)
    if not value:
        return None
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        claims = read_claims(value)
        if claims is None:
            return None
        operator = await OperatorRepository(session).get_by_username(claims.username)
        # A deactivated account keeps its hash, so the MAC alone would still pass.
        if operator is None or operator.disabled_at is not None:
            return None
        password_hash = operator.password_hash
        principal = AdminPrincipal(
            tenant_id=operator.tenant_id,
            username=operator.username,
            operator_id=operator.id,
            role=operator.role,
            display_name=operator.display_name,
            must_change_password=operator.must_change_password,
        )
    verified = verify_session(value, secret=secret, password_hash=password_hash)
    if verified is None or verified.tenant_id != principal.tenant_id:
        return None
    return principal


async def require_session(request: Request) -> AdminPrincipal:
    """Any valid caller, including an operator who still has to change a
    temporary password. Only the session probe and the profile use it."""
    settings = request.app.state.settings
    token = settings.admin_api_token
    if not token:
        # No token configured: fail closed, never fall through to "open".
        raise HTTPException(status_code=403, detail="admin API not configured")
    if _bearer_ok(request, token):
        return AdminPrincipal(tenant_id=None, username=None)
    principal = await _cookie_principal(request, secret=token)
    if principal is None:
        raise HTTPException(status_code=403, detail="invalid admin token")
    return principal


async def require_admin_token(
    principal: Annotated[AdminPrincipal, Depends(require_session)],
) -> AdminPrincipal:
    """The console's gate: a valid caller whose password is their own."""
    if principal.must_change_password:
        raise HTTPException(status_code=403, detail="password_change_required")
    return principal


SessionUser = Annotated[AdminPrincipal, Depends(require_session)]
AdminUser = Annotated[AdminPrincipal, Depends(require_admin_token)]


def _set_session_cookie(response: Response, value: str, *, secure: bool) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=value,
        max_age=SESSION_TTL_SECONDS,
        path=COOKIE_PATH,
        secure=secure,
        httponly=True,
        samesite="lax",
    )


def issue_session(response: Response, settings, operator: Operator) -> None:
    """Sign a cookie over the operator's current hash and set it."""
    cookie = mint_session(
        operator.username,
        tenant_id=operator.tenant_id,
        secret=settings.admin_api_token,
        password_hash=operator.password_hash,
    )
    _set_session_cookie(response, cookie, secure=settings.environment == "production")


auth_router = APIRouter(prefix="/admin", tags=["admin"])
router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_token)])


class LoginIn(BaseModel):
    username: str
    password: str


class PortalOut(BaseModel):
    # None: the host names no lab and several are configured; the login shows no name.
    name: str | None = None


def portal_tenant(tenants: dict[str, TenantConfig], host: str | None) -> TenantConfig | None:
    """The lab a panel host belongs to (ADR 0084); the only lab when the host is not listed."""
    hostname = (host or "").split(":")[0].strip().lower()
    for tenant in tenants.values():
        if hostname and hostname in (h.strip().lower() for h in tenant.portal_hosts):
            return tenant
    return next(iter(tenants.values())) if len(tenants) == 1 else None


@auth_router.get("/portal", response_model=PortalOut)
async def get_portal(request: Request) -> PortalOut:
    """Public: the lab's name for the login screen, resolved by Host (ADR 0084)."""
    tenants = getattr(request.app.state, "tenants", None) or {}
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    tenant = portal_tenant(tenants, host)
    return PortalOut(name=tenant.portal if tenant else None)


def client_ip(request: Request) -> str:
    """The caller's IP. Railway's edge sets ``X-Real-IP`` (the socket peer is
    the proxy, the same for everyone); locally it is the peer itself."""
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    return request.client.host if request.client else "unknown"


@auth_router.post("/login")
async def login(payload: LoginIn, request: Request, response: Response) -> dict[str, bool]:
    """Mint an httpOnly session cookie. The SPA never sees ADMIN_API_TOKEN.
    ``must_change_password`` tells the SPA to ask for a new password first.
    429 ``too_many_attempts`` after repeated failures (ADR 0087): checked
    before the password, so a throttled guess learns nothing."""
    settings = request.app.state.settings
    token = settings.admin_api_token
    if not token:
        log.warning("admin.login_not_configured")
        raise HTTPException(status_code=403, detail="admin login not configured")
    ip = client_ip(request)
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        attempts = LoginAttemptRepository(session)
        if await attempts.throttled(payload.username, ip):
            log.warning("admin.login_throttled", ip=ip)
            raise HTTPException(status_code=429, detail="too_many_attempts")
        operator = await OperatorRepository(session).get_by_username(payload.username)
        stored = operator.password_hash if operator is not None else _dummy_hash()
        ok = verify_password(payload.password, stored)
        # A deactivated account reads as a wrong password: nothing to probe.
        succeeded = operator is not None and ok and operator.disabled_at is None
        await attempts.record(payload.username, ip, succeeded=succeeded)
        if succeeded:
            issue_session(response, settings, operator)
            tenant_id = operator.tenant_id
            username = operator.username
            must_change = operator.must_change_password
    if not succeeded:
        # The failure is committed above: it counts even though this raises.
        log.info("admin.login_denied", ip=ip)
        raise HTTPException(status_code=403, detail="invalid credentials")
    log.info("admin.login_ok", username=username, tenant_id=str(tenant_id))
    return {"ok": True, "must_change_password": must_change}


@auth_router.post("/logout")
async def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return {"ok": True}


class OperatorRefOut(BaseModel):
    """An operator as the panel names them: who holds a conversation, who
    wrote a message (ADR 0085)."""

    id: uuid.UUID
    display_name: str


class ConversationOut(BaseModel):
    id: uuid.UUID
    wa_phone: str
    state: str
    updated_at: datetime
    last_message: str | None
    last_message_at: datetime | None
    sede_name: str | None = None
    created_at: datetime | None = None
    # Moves only on FSM transitions, unlike updated_at — this is what the
    # panel's queue sorts by, so a waiting patient who keeps writing stays put.
    state_changed_at: datetime | None = None
    # Read off the latest order's extraction. None until a photo is processed:
    # before that the panel only knows the phone number.
    patient_name: str | None = None
    # The latest order's last LabWin write failed, so the order needs loading
    # by hand. Splits the "derivada" queue group in two for the operator.
    labwin_failed: bool = False
    # Who has it while CONTROLADO_POR_HUMANO; null otherwise or when taken
    # before ADR 0085. The queue splits «Mías» / «De otros» on it.
    controlled_by: OperatorRefOut | None = None
    # When the patient's unanswered message arrived, while the latest message
    # is theirs; null once anyone (agent or operator) answered. The panel
    # marks taken conversations «Sin responder» on it (ADR 0085).
    awaiting_reply_since: datetime | None = None


class MessageOut(BaseModel):
    id: uuid.UUID
    direction: str
    type: str
    content: str | None
    source: str | None = None  # "agent" | "human" for outbound; None for inbound
    has_media: bool = False  # fetch it from /admin/media/{id}
    created_at: datetime
    # Who wrote a human message (ADR 0085); null before it was recorded.
    author: OperatorRefOut | None = None


class MediaOut(BaseModel):
    url: str  # presigned, self-authenticating — safe to put in an <img src>
    expires_in: int


class SedeOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str


class OrderOut(BaseModel):
    id: uuid.UUID
    status: str
    # The vision output verbatim (app.domain.order.OrderExtraction). Passed
    # through as-is: the panel maps fields to labels, this router does not
    # reshape what the model read.
    extraction: dict | None
    # Gate output (ADR 0012). Null until coverage is settled and the gates
    # have run; the panel must not paint a green check for a missing report.
    validated_data: dict | None = None
    labwin_numero: str | None
    labwin_sucursal: str | None
    created_at: datetime


class RequestOut(BaseModel):
    """The durable paper (ADR 0034). Slots keep `{value, source, at}`."""

    id: uuid.UUID | None = None
    status: str
    kind: str | None = None
    slots: dict
    needed: list[str] = []
    confirm: str = "pending"


class ResolutionOut(BaseModel):
    """The latest operator close of a handed-off case (ADR 0065).
    `operator` is null when the break-glass bearer closed it."""

    outcome: str
    protocol: str | None = None
    operator: str | None = None
    from_state: str
    created_at: datetime


class LlmCallOut(BaseModel):
    """One legacy Haiku/Jev prompt/response block for the dossier (ADR 0039;
    rows from before the tools engine)."""

    status: str
    call: str | None = None
    prompt: str | None = None
    response: str | None = None
    reason: str | None = None
    error: str | None = None
    choice: str | None = None
    confidence: float | None = None
    probabilities: dict[str, float] | None = None


class DeskToolCallOut(BaseModel):
    name: str
    input: dict = Field(default_factory=dict)
    result: dict = Field(default_factory=dict)
    error: bool = False


class DeskStepOut(BaseModel):
    text: str = ""
    tools: list[DeskToolCallOut] = Field(default_factory=list)


class DeskRunOut(BaseModel):
    """One model run of a desk turn (ADR 0061). Digits are masked."""

    status: str
    reason: str | None = None
    reply: str | None = None
    steps: list[DeskStepOut] = Field(default_factory=list)


class LlmTurnOut(BaseModel):
    """One turn of the agent, newest first. `desk` for the tools engine
    (ADR 0061); `haiku`/`haiku_render`/`jev` only on rows from before it."""

    id: uuid.UUID
    inbound_message_id: uuid.UUID
    created_at: datetime
    patient_text: str | None = None
    haiku: LlmCallOut
    haiku_render: LlmCallOut | None = None
    jev: LlmCallOut
    desk: list[DeskRunOut] | None = None


class PendingPracticeOut(BaseModel):
    as_written: str
    # ambiguous | unknown
    status: str
    # [{"abbreviation", "name"}]
    candidates: list[dict]


class ConversationDetailOut(BaseModel):
    id: uuid.UUID
    wa_phone: str
    state: str
    created_at: datetime
    updated_at: datetime
    state_changed_at: datetime | None
    sede_name: str | None
    order: OrderOut | None
    request: RequestOut | None = None
    # Set only when the last LabWin write for this order failed.
    labwin_error: str | None
    # Last write's audit status: success | failed | dry_run. Null if nothing
    # was written yet. `dry_run` means the write was logged, not executed.
    labwin_write_status: str | None = None
    # Where this environment's LabWin writes go. `mock` = mock_labwin (staging
    # / any tenant file that points at it). `lab` = a laboratory host. Never
    # shown to the patient — operator dossier only (ADR 0023).
    labwin_backend: str = "lab"
    # Per-turn agent record from `turn_debug`: the tool transcript (ADR 0061),
    # or the legacy Haiku/Jev shape for older rows (ADR 0039). Empty when no
    # turn has been logged yet. Digit runs are redacted as ``[num]``. Never tokens.
    llm_turns: list[LlmTurnOut] = []
    resolution: ResolutionOut | None = None
    # A handed-off request's lines that still need a Nomen practice: not in
    # Nomen, or several fit. The operator picks one each (ADR 0073).
    practices_to_resolve: list[PendingPracticeOut] = []
    # The same case folded by topic for the operator (ADR 0080): patient,
    # coverage, studies line by line, alta. The panel paints this one.
    dossier: DossierOut | None = None
    # Who has it while CONTROLADO_POR_HUMANO (ADR 0085).
    controlled_by: OperatorRefOut | None = None


class WriteMessageIn(BaseModel):
    body: str


class TakeControlIn(BaseModel):
    # Who the panel showed holding the conversation (null: nobody). When
    # someone else has it by now, taking is refused (ADR 0085): an operator
    # never takes a conversation away from someone they did not see.
    expected_holder: uuid.UUID | None = None


class FinalizeIn(BaseModel):
    outcome: CaseOutcome
    # Required for `loaded_by_hand`; ignored otherwise.
    protocol: str | None = Field(default=None, max_length=PROTOCOL_MAX_LENGTH)


class ReportIn(BaseModel):
    # Optional: what the agent got wrong, in the operator's words.
    note: str | None = Field(default=None, max_length=agent_reports.NOTE_MAX_LENGTH)


class ReportOut(BaseModel):
    id: uuid.UUID


class ConversationStateOut(BaseModel):
    id: uuid.UUID
    state: str


class SessionOut(BaseModel):
    username: str | None = None
    tenant_display_name: str | None = None
    # operator | admin; None for the bearer. Only an admin edits configuration.
    role: str | None = None
    # None for the bearer.
    operator_id: uuid.UUID | None = None
    display_name: str | None = None
    # The console stays closed until the operator sets their own (ADR 0085).
    must_change_password: bool = False


def _tenant_display_name(request: Request, slug: str, name: str) -> str:
    """The lab's portal name from its config (ADR 0084); ``LAB DEMO`` → ``Lab Demo`` without one."""
    config = (getattr(request.app.state, "tenants", None) or {}).get(slug)
    if config is not None:
        return config.portal
    return " ".join(part.capitalize() for part in name.split())


def _holder_out(conversation: Conversation, name: str | None) -> OperatorRefOut | None:
    holder = conversation.controlled_by_operator_id
    if holder is None or conversation.state != ConversationState.CONTROLADO_POR_HUMANO.value:
        return None
    return OperatorRefOut(id=holder, display_name=name or "")


async def _holder_name(session, conversation: Conversation) -> str | None:
    if conversation.controlled_by_operator_id is None:
        return None
    operator = await session.get(Operator, conversation.controlled_by_operator_id)
    return operator.display_name if operator is not None else None


def _holder_conflict(code: str, message: str, holder: str | None) -> HTTPException:
    """409 the panel can explain: who has the conversation now."""
    return HTTPException(
        status_code=409, detail={"code": code, "message": message, "holder": holder}
    )


async def ensure_holder(session, conversation: Conversation, principal: AdminPrincipal) -> None:
    """A taken conversation is its holder's (ADR 0085): another operator
    takes it first. No holder (taken before ADR 0085) and the bearer pass."""
    holder = conversation.controlled_by_operator_id
    if (
        conversation.state == ConversationState.CONTROLADO_POR_HUMANO.value
        and holder is not None
        and principal.operator_id is not None
        and holder != principal.operator_id
    ):
        name = await _holder_name(session, conversation)
        raise _holder_conflict("not_holder", f"La tiene {name}. Tomala primero.", name)


async def _get_conversation_or_404(
    session, conversation_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    if tenant_id is not None and conversation.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="conversation not found")
    return conversation


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    request: Request,
    principal: AdminUser,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[ConversationOut]:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        rows = await ConversationRepository(session).list_with_last_message(
            state, limit, offset, tenant_id=principal.tenant_id
        )
    return [
        ConversationOut(
            id=row.conversation.id,
            wa_phone=row.conversation.wa_phone,
            state=row.conversation.state,
            updated_at=row.conversation.updated_at,
            last_message=row.last_message,
            last_message_at=row.last_message_at,
            sede_name=row.sede_name,
            created_at=row.conversation.created_at,
            state_changed_at=row.conversation.state_changed_at,
            patient_name=_patient_name(row.extraction),
            labwin_failed=row.labwin_failed,
            controlled_by=_holder_out(row.conversation, row.holder_name),
            awaiting_reply_since=row.last_message_at if row.last_direction == "in" else None,
        )
        for row in rows
    ]


@auth_router.get("/session", response_model=SessionOut)
async def get_session(request: Request, principal: SessionUser) -> SessionOut:
    tenant_display_name = None
    if principal.tenant_id is not None:
        sessionmaker = request.app.state.sessionmaker
        async with sessionmaker() as session:
            tenant = await session.get(Tenant, principal.tenant_id)
            if tenant is not None:
                tenant_display_name = _tenant_display_name(request, tenant.slug, tenant.name)
    return SessionOut(
        username=principal.username,
        tenant_display_name=tenant_display_name,
        role=principal.role,
        operator_id=principal.operator_id,
        display_name=principal.display_name,
        must_change_password=principal.must_change_password,
    )


@router.get("/sedes", response_model=list[SedeOut])
async def list_sedes(request: Request, principal: AdminUser) -> list[SedeOut]:
    """Branches, for the panel's sede filter."""
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        stmt = select(Sede).order_by(Sede.name)
        if principal.tenant_id is not None:
            stmt = stmt.where(Sede.tenant_id == principal.tenant_id)
        result = await session.execute(stmt)
        sedes = result.scalars().all()
    return [SedeOut(id=s.id, slug=s.slug, name=s.name) for s in sedes]


def _labwin_backend(settings, sede_url: str | None) -> str:
    """Whether writes in this environment hit mock_labwin.

    Prefer the sede that actually received the last write. Before any write,
    fall back to the tenant file: staging points every sede at the mock;
    production does not.
    """
    if sede_url and "mock-labwin" in sede_url:
        return "mock"
    try:
        tenants = settings.load_tenants()
    except Exception:  # noqa: BLE001 — dossier still renders without this flag
        return "lab"
    if any("mock-labwin" in (s.labwin_base_url or "") for t in tenants for s in t.sedes):
        return "mock"
    return "lab"


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str) and value.strip() != "" and "[num]" not in value:
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _as_float_map(value: Any) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, float] = {}
    for key, item in value.items():
        number = _as_float(item)
        if number is not None:
            out[str(key)] = number
    return out


def _parse_json_object(text: Any) -> dict | None:
    if not isinstance(text, str) or "[num]" in text:
        return None
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _llm_call_out(payload: dict | None, *, jev: bool = False) -> LlmCallOut:
    data = payload if isinstance(payload, dict) else {}
    parsed = _parse_json_object(data.get("response")) if jev else None
    jsonb_probabilities = _as_float_map(data.get("probabilities"))
    parsed_probabilities = _as_float_map(parsed.get("probabilities") if parsed else None)
    # Keep the real Choice distribution. Never copy confidence onto the winner.
    if len(jsonb_probabilities) >= len(parsed_probabilities):
        probabilities = jsonb_probabilities or parsed_probabilities
    else:
        probabilities = parsed_probabilities
    confidence = _as_float(data.get("confidence"))
    if confidence is None and parsed is not None:
        confidence = _as_float(parsed.get("confidence"))
    choice = data.get("choice")
    if not isinstance(choice, str) or not choice:
        parsed_choice = parsed.get("choice") if parsed is not None else None
        choice = parsed_choice if isinstance(parsed_choice, str) and parsed_choice else None
    response = data.get("response") if isinstance(data.get("response"), str) else None
    if jev:
        if isinstance(response, str) and "[num]" in response:
            response = None
            parsed_probabilities = {}
        stored_is_tiny = len(parsed_probabilities) <= 1
        have_full_map = len(probabilities) > 1
        if response is None or (stored_is_tiny and have_full_map):
            if probabilities or confidence is not None or choice:
                response = json.dumps(
                    {
                        "choice": choice,
                        "probabilities": probabilities,
                        "confidence": confidence,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
    return LlmCallOut(
        status=str(data.get("status") or "skipped"),
        call=data.get("call"),
        prompt=data.get("prompt"),
        response=response,
        reason=data.get("reason"),
        error=data.get("error"),
        choice=choice,
        confidence=confidence,
        probabilities=probabilities or None,
    )


def _llm_turn_out(row) -> LlmTurnOut:
    haiku = row.haiku if isinstance(row.haiku, dict) else {}
    render = haiku.get("render") if isinstance(haiku.get("render"), dict) else None
    desk = None
    if haiku.get("engine") == "desk":
        runs = [haiku, *[f for f in haiku.get("followups", []) if isinstance(f, dict)]]
        desk = [_desk_run_out(run) for run in runs]
    return LlmTurnOut(
        id=row.id,
        inbound_message_id=row.inbound_message_id,
        created_at=row.created_at,
        patient_text=row.patient_text,
        haiku=_llm_call_out(haiku),
        haiku_render=_llm_call_out(render) if render is not None else None,
        jev=_llm_call_out(row.jev if isinstance(row.jev, dict) else {}, jev=True),
        desk=desk,
    )


def _desk_run_out(run: dict) -> DeskRunOut:
    steps = []
    for step in run.get("transcript") or []:
        if not isinstance(step, dict):
            continue
        tools = [
            DeskToolCallOut(
                name=str(t.get("name") or ""),
                input=t.get("input") if isinstance(t.get("input"), dict) else {},
                result=t.get("result") if isinstance(t.get("result"), dict) else {},
                error=bool(t.get("error")),
            )
            for t in step.get("tools") or []
            if isinstance(t, dict)
        ]
        steps.append(DeskStepOut(text=str(step.get("text") or ""), tools=tools))
    return DeskRunOut(
        status=str(run.get("status") or "ok"),
        reason=run.get("reason") or None,
        reply=run.get("reply"),
        steps=steps,
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation(
    conversation_id: uuid.UUID, request: Request, principal: AdminUser
) -> ConversationDetailOut:
    """The dossier panel: conversation, sede, the latest request form
    (status, kind, slots with sources, needed), the latest order, and the
    agent's record of recent turns (`turn_debug`: the tool transcript since
    ADR 0061, the Haiku/Jev shape before it). Digit runs are redacted.

    Gate findings travel as `order.validated_data` once the gates have run; until
    then the field is null and the panel must not invent a pass. Patient
    history is still absent — there is no patient table.
    """
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        dossier = await ConversationRepository(session).get_dossier(
            conversation_id, tenant_id=principal.tenant_id
        )
    if dossier is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    conversation, order = dossier.conversation, dossier.order
    request_out = None
    pending: list[PendingPracticeOut] = []
    form = to_form(dossier.request) if dossier.request is not None else None
    handed_off = ConversationState(conversation.state) in CROSS_CUTTING_STATES
    # The latest order and close may belong to an earlier request of the same
    # patient: with a request, only its own order and a close after it count.
    case_order = (
        order if form is None or (order is not None and order.id == form.order_id) else None
    )
    case_resolution = dossier.resolution
    if (
        case_resolution is not None
        and dossier.request is not None
        and case_resolution.resolution.created_at < dossier.request.created_at
    ):
        case_resolution = None
    if form is not None and handed_off:
        pending = [PendingPracticeOut(**p.__dict__) for p in pending_practices(form, case_order)]
    if dossier.request is not None:
        row = dossier.request
        request_out = RequestOut(
            id=row.id,
            status=row.status,
            kind=row.kind,
            slots=row.slots or {},
            needed=list(row.needed or []),
            confirm=row.confirm,
        )
    return ConversationDetailOut(
        id=conversation.id,
        wa_phone=conversation.wa_phone,
        state=conversation.state,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        state_changed_at=conversation.state_changed_at,
        sede_name=dossier.sede_name,
        order=(
            OrderOut(
                id=order.id,
                status=order.status,
                extraction=order.extraction,
                validated_data=order.validated_data,
                labwin_numero=order.labwin_numero,
                labwin_sucursal=order.labwin_sucursal,
                created_at=order.created_at,
            )
            if order is not None
            else None
        ),
        request=request_out,
        labwin_error=dossier.labwin_error,
        labwin_write_status=dossier.labwin_write_status,
        labwin_backend=_labwin_backend(request.app.state.settings, dossier.labwin_base_url),
        llm_turns=[_llm_turn_out(row) for row in dossier.llm_turns],
        resolution=(
            ResolutionOut(
                outcome=dossier.resolution.resolution.outcome,
                protocol=dossier.resolution.resolution.protocol,
                operator=dossier.resolution.operator_username,
                from_state=dossier.resolution.resolution.from_state,
                created_at=dossier.resolution.resolution.created_at,
            )
            if dossier.resolution is not None
            else None
        ),
        practices_to_resolve=pending,
        dossier=build_dossier(
            order=case_order,
            form=form,
            sede_name=dossier.sede_name,
            write_status=dossier.labwin_write_status if case_order is not None else None,
            resolution_protocol=case_resolution.resolution.protocol if case_resolution else None,
            # Findings stop blocking once the case is done or an operator closed it.
            live=conversation.state != ConversationState.DONE.value
            and not (case_resolution is not None and not handed_off),
            needed=list(dossier.request.needed or []) if dossier.request is not None else None,
        ),
        controlled_by=_holder_out(conversation, dossier.holder_name),
    )


@router.get("/media/{message_id}", response_model=MediaOut)
async def get_media(message_id: uuid.UUID, request: Request, principal: AdminUser) -> MediaOut:
    """Hand back a short-lived signed URL for a message's media object.

    JSON rather than a 302, deliberately: every /admin route requires the
    bearer header, and an `<img>` tag cannot send one — a redirect here would
    be fetched unauthenticated by the browser and die on 403 before reaching
    the bucket. The presigned URL authenticates itself, so the panel fetches it
    with the token and then renders `<img src={url}>`.

    Not a proxy either: the bytes go straight from the bucket to the operator's
    browser, and the app never holds an order photo in memory to forward it.
    """
    storage = getattr(request.app.state, "storage", None)
    if storage is None:
        raise HTTPException(status_code=503, detail="media storage not configured")
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        row = (
            await session.execute(
                select(Message, Tenant.slug, Conversation.tenant_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(Tenant, Tenant.id == Conversation.tenant_id)
                .where(Message.id == message_id)
            )
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="message not found")
        message, tenant_slug, conversation_tenant_id = row
        if principal.tenant_id is not None and conversation_tenant_id != principal.tenant_id:
            raise HTTPException(status_code=404, detail="message not found")
        # media_ref holds Meta's media id, not a bucket key: the key is derived
        # from the message (ADR 0009). Without it there was never an upload.
        if not message.media_ref or not message.wa_message_id:
            raise HTTPException(status_code=404, detail="message has no media")
        wa_message_id = message.wa_message_id

    try:
        for key in media_key_candidates(tenant_slug, wa_message_id):
            if await storage.exists(key):
                url = await storage.presigned_url(key, expires_in=MEDIA_URL_TTL_SECONDS)
                return MediaOut(url=url, expires_in=MEDIA_URL_TTL_SECONDS)
    except StorageError as exc:
        log.warning("admin.media_lookup_failed", message_id=str(message_id), error=str(exc))
        raise HTTPException(status_code=502, detail="could not read media") from exc
    # The message announced media but nothing was ever uploaded — extraction
    # may still be running, or it failed before the upload.
    raise HTTPException(status_code=404, detail="media object not found")


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def get_conversation_messages(
    conversation_id: uuid.UUID, request: Request, principal: AdminUser
) -> list[MessageOut]:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        messages = await MessageRepository(session).list_for_conversation(conversation_id)
        author_ids = {m.operator_id for m in messages if m.operator_id is not None}
        names = (
            dict(
                (
                    await session.execute(
                        select(Operator.id, Operator.display_name).where(
                            Operator.id.in_(author_ids)
                        )
                    )
                ).all()
            )
            if author_ids
            else {}
        )
    return [
        MessageOut(
            id=m.id,
            direction=m.direction,
            type=m.type,
            content=m.content,
            source=m.source,
            has_media=bool(m.media_ref),
            created_at=m.created_at,
            author=(
                OperatorRefOut(id=m.operator_id, display_name=names.get(m.operator_id, ""))
                if m.operator_id is not None
                else None
            ),
        )
        for m in messages
    ]


@router.post("/conversations/{conversation_id}/take-control", response_model=ConversationStateOut)
async def take_control_endpoint(
    conversation_id: uuid.UUID,
    request: Request,
    principal: AdminUser,
    body: TakeControlIn | None = None,
) -> ConversationStateOut:
    """The calling operator takes the conversation (ADR 0085), also from
    another operator who holds it — but only the holder the panel showed
    (`expected_holder`); 409 `holder_changed` when it moved since. The bearer
    has no person to hold it: 403."""
    if principal.operator_id is None:
        raise HTTPException(status_code=403, detail="taking control needs an operator session")
    expected = body.expected_holder if body is not None else None
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        conversations = ConversationRepository(session)
        await conversations.acquire_lock(conversation_id)
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        holder = (
            conversation.controlled_by_operator_id
            if conversation.state == ConversationState.CONTROLADO_POR_HUMANO.value
            else None
        )
        if holder is not None and holder not in (principal.operator_id, expected):
            name = await _holder_name(session, conversation)
            raise _holder_conflict("holder_changed", f"Ahora la tiene {name}.", name)
        try:
            previous = await take_control(session, conversation, principal.operator_id)
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        state = conversation.state
    log.info(
        "admin.take_control",
        conversation_id=str(conversation_id),
        operator=principal.username,
        taken_from=str(previous) if previous and previous != principal.operator_id else None,
    )
    return ConversationStateOut(id=conversation_id, state=state)


@router.post("/conversations/{conversation_id}/return-control", response_model=ConversationStateOut)
async def return_control_endpoint(
    conversation_id: uuid.UUID, request: Request, principal: AdminUser
) -> ConversationStateOut:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        conversations = ConversationRepository(session)
        await conversations.acquire_lock(conversation_id)
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        await ensure_holder(session, conversation, principal)
        try:
            await return_control(session, conversation)
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        state = conversation.state
    log.info("admin.return_control", conversation_id=str(conversation_id))
    return ConversationStateOut(id=conversation_id, state=state)


@router.post("/conversations/{conversation_id}/finalize", response_model=ConversationStateOut)
async def finalize_endpoint(
    conversation_id: uuid.UUID, body: FinalizeIn, request: Request, principal: AdminUser
) -> ConversationStateOut:
    """Close a handed-off case with an outcome (ADR 0065). 409 unless the
    conversation is DERIVADO_HUMANO or CONTROLADO_POR_HUMANO; 422 when a
    hand-loaded order comes without a protocol. Sends nothing to the patient."""
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        conversations = ConversationRepository(session)
        await conversations.acquire_lock(conversation_id)
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        await ensure_holder(session, conversation, principal)
        try:
            await finalize_case(
                session,
                conversation,
                body.outcome,
                protocol=body.protocol,
                operator_id=principal.operator_id,
            )
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except InvalidResolution as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        state = conversation.state
    log.info(
        "admin.finalized",
        conversation_id=str(conversation_id),
        outcome=body.outcome.value,
        operator=principal.username,
    )
    return ConversationStateOut(id=conversation_id, state=state)


@router.post("/conversations/{conversation_id}/messages", response_model=ConversationStateOut)
async def write_as_human(
    conversation_id: uuid.UUID, body: WriteMessageIn, request: Request, principal: AdminUser
) -> ConversationStateOut:
    """Enqueue a human-authored reply. Only the operator holding the
    conversation writes (ADR 0085): 409 `not_taken` when nobody took it,
    `not_holder` when someone else did. The sent message is logged as
    outbound once the worker delivers it."""
    if principal.operator_id is None:
        raise HTTPException(status_code=403, detail="writing needs an operator session")
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        await ConversationRepository(session).acquire_lock(conversation_id)
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        if conversation.state != ConversationState.CONTROLADO_POR_HUMANO.value:
            raise _holder_conflict("not_taken", "Tomá la conversación para escribir.", None)
        if conversation.controlled_by_operator_id != principal.operator_id:
            name = await _holder_name(session, conversation)
            if name is None:
                raise _holder_conflict("not_taken", "Tomá la conversación para escribir.", None)
            raise _holder_conflict("not_holder", f"La tiene {name}. Tomala primero.", name)
        await enqueue_reply(
            session, conversation, body.body, source="human", operator_id=principal.operator_id
        )
        state = conversation.state
    log.info("admin.message_written", conversation_id=str(conversation_id))
    return ConversationStateOut(id=conversation_id, state=state)


@router.post("/conversations/{conversation_id}/report", response_model=ReportOut)
async def report_agent(
    conversation_id: uuid.UUID, body: ReportIn, request: Request, principal: AdminUser
) -> ReportOut:
    """Report something the agent got wrong (ADR 0086): freezes the
    conversation into `agent_reports` and enqueues its Slack post. Any state;
    reads the conversation without changing it, so no lock. Sends nothing to
    the patient."""
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        report = await agent_reports.create(
            session,
            conversation,
            note=body.note,
            operator_id=principal.operator_id,
            reported_by=principal.display_name or principal.username,
        )
        report_id = report.id
    log.info(
        "admin.agent_reported",
        conversation_id=str(conversation_id),
        report_id=str(report_id),
        operator=principal.username,
        has_note=bool(body.note and body.note.strip()),
    )
    return ReportOut(id=report_id)
