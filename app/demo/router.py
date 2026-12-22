"""The demo chat: a patient's end of the conversation without WhatsApp.

Messages enter through ``IngestService`` exactly like Meta's webhook, so the
debounce, the outbox, the engine and the panel behave as in production. The
transcript the engine records per turn is shown beside the chat, so the
agent's decisions and tool calls can be followed.
"""

import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.demo.sample_order import sample_order
from app.domain.tenant import Tenant
from app.models import Conversation, Message, TurnDebug, WhatsAppNumber
from app.providers.local import FILES_PATH
from app.providers.storage import StorageError, media_key_candidates
from app.providers.whatsapp import MAX_MEDIA_BYTES, TAP_TYPE, InboundMessage

router = APIRouter(prefix="/demo", tags=["demo"])

PAGE = Path(__file__).with_name("chat.html")
PHONE_PATTERN = r"^54900\d{8}$"  # not a real Argentine number
MEDIA_TYPES = {
    "image/png": "image",
    "image/jpeg": "image",
    "image/webp": "image",
    "application/pdf": "pdf",
}


class MessageIn(BaseModel):
    phone: str = Field(pattern=PHONE_PATTERN)
    text: str = Field(min_length=1, max_length=4096)
    tapped: bool = False


def _laboratory(request: Request) -> Tenant:
    """The first configured laboratory that has a number."""
    for tenant in request.app.state.tenants.values():
        if tenant.wa_numbers:
            return tenant
    raise HTTPException(status_code=503, detail="no laboratory number configured")


def _number(request: Request) -> str:
    return _laboratory(request).wa_numbers[0].phone_number_id


async def _file(request: Request, message: Message) -> str | None:
    """Where the page can load a received photo; None until it is stored."""
    if not message.media_ref or not message.wa_message_id:
        return None
    storage = request.app.state.storage
    for key in media_key_candidates(_laboratory(request).id, message.wa_message_id):
        if await storage.exists(key):
            return await storage.presigned_url(key)
    return None


@router.get("", response_class=HTMLResponse)
async def page() -> str:
    return PAGE.read_text(encoding="utf-8")


@router.get("/sample-order.png")
async def sample() -> Response:
    return Response(sample_order(datetime.now(UTC)), media_type="image/png")


@router.post("/messages", status_code=202)
async def send(request: Request, body: MessageIn) -> dict:
    await request.app.state.ingest.accept(
        InboundMessage(
            wa_message_id=f"demo.in.{uuid.uuid4()}",
            from_phone=body.phone,
            phone_number_id=_number(request),
            type=TAP_TYPE if body.tapped else "text",
            text=body.text,
        )
    )
    return {"ok": True}


@router.post("/photo", status_code=202)
async def send_photo(request: Request, phone: str) -> dict:
    """The raw file as the body; its Content-Type says what it is."""
    if not (phone.startswith("54900") and phone.isdigit() and len(phone) == 13):
        raise HTTPException(status_code=422, detail="not a demo phone")
    mime = request.headers.get("content-type", "").split(";")[0]
    if mime not in MEDIA_TYPES:
        raise HTTPException(status_code=415, detail="send a PNG, JPEG, WebP or PDF")
    content = await request.body()
    if not content or len(content) > MAX_MEDIA_BYTES:
        raise HTTPException(status_code=413, detail="empty or too large")
    await request.app.state.ingest.accept(
        InboundMessage(
            wa_message_id=f"demo.in.{uuid.uuid4()}",
            from_phone=phone,
            phone_number_id=_number(request),
            type=MEDIA_TYPES[mime],
            media_id=request.app.state.whatsapp.add_media(content, mime),
        )
    )
    return {"ok": True}


@router.get("/messages")
async def conversation(request: Request, phone: str) -> dict:
    """The thread and, per turn, the engine's tool transcript (digits masked)."""
    async with request.app.state.sessionmaker() as session:
        row = (
            await session.execute(
                select(Conversation)
                .join(WhatsAppNumber, WhatsAppNumber.id == Conversation.whatsapp_number_id)
                .where(
                    WhatsAppNumber.phone_number_id == _number(request),
                    Conversation.wa_phone == phone,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return {"state": None, "messages": [], "turns": []}
        messages = (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == row.id)
                .order_by(Message.created_at, Message.id)
            )
        ).scalars()
        turns = (
            await session.execute(
                select(TurnDebug)
                .where(TurnDebug.conversation_id == row.id)
                .order_by(TurnDebug.created_at)
            )
        ).scalars()
        options = request.app.state.whatsapp.options
        return {
            "state": row.state,
            "messages": [
                {
                    "id": str(m.id),
                    "mine": m.direction == "in",
                    "type": m.type,
                    # The thread keeps the options as text; the page shows buttons.
                    "text": m.content.partition("\n\n[Opciones: ")[0] if m.content else m.content,
                    "source": m.source,
                    "options": options.get(m.wa_message_id or "", []),
                    "file": await _file(request, m),
                }
                for m in messages
            ],
            "turns": [_turn(t.haiku or {}) for t in turns],
        }


def _turn(payload: dict) -> dict:
    steps = list(payload.get("transcript") or [])
    for later in payload.get("followups") or []:
        steps.extend(later.get("transcript") or [])
    return {
        "status": payload.get("status"),
        "reason": payload.get("reason"),
        "tools": [
            {"name": t["name"], "input": t["input"], "result": t["result"], "error": t["error"]}
            for step in steps
            for t in step.get("tools") or []
        ],
    }


@router.get(FILES_PATH.removeprefix("/demo") + "/{key:path}")
async def stored_file(request: Request, key: str, filename: str | None = None) -> FileResponse:
    try:
        path = request.app.state.storage.path(key)
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="not found") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(path, filename=filename)
