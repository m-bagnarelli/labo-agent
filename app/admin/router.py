"""Endpoints for the Retool operator panel: list conversations, view a
conversation's history, take control, write as a human, return control.

Auth: a single shared bearer token (CLAUDE.md decision — no per-operator
identity in F1). Fail-closed like the webhook's app-secret check in F0: an
unconfigured ADMIN_API_TOKEN rejects every request rather than allowing an
unauthenticated admin surface. Every business rule (valid FSM transitions,
the advisory lock, the outbox contract) is enforced by the existing
`app.services.handoff` helpers and repositories — this router only adapts
HTTP to them, no logic is duplicated here.
"""

import hmac
import uuid
from datetime import datetime

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.models import Conversation
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.services.handoff import InvalidTransition, enqueue_reply, return_control, take_control

log = structlog.get_logger(__name__)


async def require_admin_token(request: Request) -> None:
    settings = request.app.state.settings
    token = settings.admin_api_token
    if not token:
        # No token configured: fail closed, never fall through to "open".
        raise HTTPException(status_code=403, detail="admin API not configured")
    scheme, _, provided = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(provided, token):
        raise HTTPException(status_code=403, detail="invalid admin token")


router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_token)])


class ConversationOut(BaseModel):
    id: uuid.UUID
    wa_phone: str
    state: str
    updated_at: datetime
    last_message: str | None
    last_message_at: datetime | None


class MessageOut(BaseModel):
    id: uuid.UUID
    direction: str
    type: str
    content: str | None
    source: str | None = None  # "agent" | "human" for outbound; None for inbound
    created_at: datetime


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
            id=conversation.id,
            wa_phone=conversation.wa_phone,
            state=conversation.state,
            updated_at=conversation.updated_at,
            last_message=content,
            last_message_at=created_at,
        )
        for conversation, content, created_at in rows
    ]


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def get_conversation_messages(conversation_id: uuid.UUID, request: Request) -> list[MessageOut]:
    sessionmaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        await _get_conversation_or_404(session, conversation_id)
        messages = await MessageRepository(session).list_for_conversation(conversation_id)
    return [
        MessageOut(
            id=m.id, direction=m.direction, type=m.type, content=m.content,
            source=m.source, created_at=m.created_at,
        )
        for m in messages
    ]


@router.post("/conversations/{conversation_id}/take-control", response_model=ConversationStateOut)
async def take_control_endpoint(conversation_id: uuid.UUID, request: Request) -> ConversationStateOut:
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
async def return_control_endpoint(conversation_id: uuid.UUID, request: Request) -> ConversationStateOut:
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
