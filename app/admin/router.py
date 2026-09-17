"""Endpoints for the operator panel: list conversations, view a
conversation's history, take control, write as a human, return control.

The in-house SPA (``/admin-ui/``, ADR 0027) is the operator client. Existing
callers may still send ``Authorization: Bearer ADMIN_API_TOKEN``. The SPA
never holds that token: it logs in with ``ADMIN_UI_USERNAME`` /
``ADMIN_UI_PASSWORD`` and an httpOnly session cookie.

Auth is fail-closed like the webhook's app-secret check in F0: an unconfigured
``ADMIN_API_TOKEN`` rejects every protected request rather than allowing an
open admin surface. Login is also fail-closed if the UI username or password
is unset. Every business rule (valid FSM transitions, the advisory lock, the
outbox contract) is enforced by the existing `app.services.handoff` helpers
and repositories — this router only adapts HTTP to them, no logic is
duplicated here.
"""

import hashlib
import hmac
import uuid
from datetime import datetime

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.admin.session import (
    COOKIE_NAME,
    COOKIE_PATH,
    SESSION_TTL_SECONDS,
    mint_session,
    verify_session,
)
from app.models import Conversation, Message, Sede, Tenant
from app.providers.storage import StorageError, media_key_candidates
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.services.handoff import InvalidTransition, enqueue_reply, return_control, take_control

log = structlog.get_logger(__name__)

# Short on purpose: the URL is minted per panel render, and a leaked one
# should stop working quickly.
MEDIA_URL_TTL_SECONDS = 300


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


def _cookie_ok(request: Request, *, token: str, username: str, password: str) -> bool:
    if not username or not password:
        return False
    value = request.cookies.get(COOKIE_NAME)
    if not value:
        return False
    return verify_session(value, secret=token, password=password, username=username)


async def require_admin_token(request: Request) -> None:
    settings = request.app.state.settings
    token = settings.admin_api_token
    if not token:
        # No token configured: fail closed, never fall through to "open".
        raise HTTPException(status_code=403, detail="admin API not configured")
    if _bearer_ok(request, token):
        return
    if _cookie_ok(
        request,
        token=token,
        username=settings.admin_ui_username,
        password=settings.admin_ui_password,
    ):
        return
    raise HTTPException(status_code=403, detail="invalid admin token")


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


auth_router = APIRouter(prefix="/admin", tags=["admin"])
router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_token)])


class LoginIn(BaseModel):
    username: str
    password: str


@auth_router.post("/login")
async def login(payload: LoginIn, request: Request, response: Response) -> dict[str, bool]:
    """Mint an httpOnly session cookie. The SPA never sees ADMIN_API_TOKEN."""
    settings = request.app.state.settings
    token = settings.admin_api_token
    username = settings.admin_ui_username
    password = settings.admin_ui_password
    if not token or not username or not password:
        log.warning("admin.login_not_configured")
        raise HTTPException(status_code=403, detail="admin login not configured")
    user_ok = _secrets_match(payload.username, username)
    pass_ok = _secrets_match(payload.password, password)
    if not user_ok or not pass_ok:
        log.info("admin.login_denied")
        raise HTTPException(status_code=403, detail="invalid credentials")
    _set_session_cookie(
        response,
        mint_session(username, secret=token, password=password),
        secure=settings.environment == "production",
    )
    log.info("admin.login_ok")
    return {"ok": True}


@auth_router.post("/logout")
async def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return {"ok": True}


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


class MessageOut(BaseModel):
    id: uuid.UUID
    direction: str
    type: str
    content: str | None
    source: str | None = None  # "agent" | "human" for outbound; None for inbound
    has_media: bool = False  # fetch it from /admin/media/{id}
    created_at: datetime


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


class ConversationDetailOut(BaseModel):
    id: uuid.UUID
    wa_phone: str
    state: str
    created_at: datetime
    updated_at: datetime
    state_changed_at: datetime | None
    sede_name: str | None
    order: OrderOut | None
    # Set only when the last LabWin write for this order failed.
    labwin_error: str | None
    # Last write's audit status: success | failed | dry_run. Null if nothing
    # was written yet. `dry_run` means the write was logged, not executed.
    labwin_write_status: str | None = None
    # Where this environment's LabWin writes go. `mock` = mock_labwin (staging
    # / any tenant file that points at it). `lab` = a laboratory host. Never
    # shown to the patient — operator dossier only (ADR 0023).
    labwin_backend: str = "lab"


class WriteMessageIn(BaseModel):
    body: str


class ConversationStateOut(BaseModel):
    id: uuid.UUID
    state: str


async def _get_conversation_or_404(session, conversation_id: uuid.UUID) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    return conversation


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    request: Request, state: str | None = None, limit: int = 50, offset: int = 0
) -> list[ConversationOut]:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        rows = await ConversationRepository(session).list_with_last_message(state, limit, offset)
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
        )
        for row in rows
    ]


@router.get("/sedes", response_model=list[SedeOut])
async def list_sedes(request: Request) -> list[SedeOut]:
    """Branches, for the panel's sede filter."""
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        result = await session.execute(select(Sede).order_by(Sede.name))
        sedes = result.scalars().all()
    return [SedeOut(id=s.id, slug=s.slug, name=s.name) for s in sedes]


def _labwin_backend(settings, sede_url: str | None) -> str:
    """Whether writes in this environment hit mock_labwin.

    Prefer the sede that actually received the last write. Before any write,
    `conversations.sede_id` is empty (the flow only stores
    `context["order_sede_id"]`), so fall back to the tenant file: staging
    points every sede at the mock; production does not.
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


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation(conversation_id: uuid.UUID, request: Request) -> ConversationDetailOut:
    """The dossier panel: conversation, sede and the latest order's extraction.

    Gate findings travel as `order.validated_data` once F3.2 has run; until
    then the field is null and the panel must not invent a pass. Patient
    history is still absent — there is no patient table.
    """
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        dossier = await ConversationRepository(session).get_dossier(conversation_id)
    if dossier is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    conversation, order = dossier.conversation, dossier.order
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
        labwin_error=dossier.labwin_error,
        labwin_write_status=dossier.labwin_write_status,
        labwin_backend=_labwin_backend(request.app.state.settings, dossier.labwin_base_url),
    )


@router.get("/media/{message_id}", response_model=MediaOut)
async def get_media(message_id: uuid.UUID, request: Request) -> MediaOut:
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
                select(Message, Tenant.slug)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(Tenant, Tenant.id == Conversation.tenant_id)
                .where(Message.id == message_id)
            )
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="message not found")
        message, tenant_slug = row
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
    conversation_id: uuid.UUID, request: Request
) -> list[MessageOut]:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        await _get_conversation_or_404(session, conversation_id)
        messages = await MessageRepository(session).list_for_conversation(conversation_id)
    return [
        MessageOut(
            id=m.id,
            direction=m.direction,
            type=m.type,
            content=m.content,
            source=m.source,
            has_media=bool(m.media_ref),
            created_at=m.created_at,
        )
        for m in messages
    ]


@router.post("/conversations/{conversation_id}/take-control", response_model=ConversationStateOut)
async def take_control_endpoint(
    conversation_id: uuid.UUID, request: Request
) -> ConversationStateOut:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        conversations = ConversationRepository(session)
        await conversations.acquire_lock(conversation_id)
        conversation = await _get_conversation_or_404(session, conversation_id)
        try:
            await take_control(session, conversation)
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        state = conversation.state
    log.info("admin.take_control", conversation_id=str(conversation_id))
    return ConversationStateOut(id=conversation_id, state=state)


@router.post("/conversations/{conversation_id}/return-control", response_model=ConversationStateOut)
async def return_control_endpoint(
    conversation_id: uuid.UUID, request: Request
) -> ConversationStateOut:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        conversations = ConversationRepository(session)
        await conversations.acquire_lock(conversation_id)
        conversation = await _get_conversation_or_404(session, conversation_id)
        try:
            await return_control(session, conversation)
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        state = conversation.state
    log.info("admin.return_control", conversation_id=str(conversation_id))
    return ConversationStateOut(id=conversation_id, state=state)


@router.post("/conversations/{conversation_id}/messages", response_model=ConversationStateOut)
async def write_as_human(
    conversation_id: uuid.UUID, body: WriteMessageIn, request: Request
) -> ConversationStateOut:
    """Enqueue a human-authored reply. Does not require CONTROLADO_POR_HUMANO
    — an operator may want to send one message without formally taking over
    (the sent message is logged as outbound once the worker delivers it)."""
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        conversation = await _get_conversation_or_404(session, conversation_id)
        await enqueue_reply(session, conversation, body.body, source="human")
        state = conversation.state
    log.info("admin.message_written", conversation_id=str(conversation_id))
    return ConversationStateOut(id=conversation_id, state=state)
