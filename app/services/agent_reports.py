"""Operator reports of the agent → Slack (ADR 0086).

An operator flags something the agent got wrong from the console. `create`
freezes the conversation into `agent_reports.snapshot` and enqueues its Slack
delivery in the same transaction; the outbox worker runs `deliver`, which
posts a summary to the reports channel and the transcript in its thread.

The snapshot keeps the text as stored (same trust boundary as `messages`);
what goes to Slack is masked: phone numbers become `[tel]` and every digit
run (DNI, credential numbers) `[num]`. Media never leaves: a photo is `[foto]`.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta, timezone

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import AgentReport, Conversation, Operator, Tenant
from app.observability import mask_digit_runs, mask_sensitive
from app.providers.slack import SlackChannel, SlackNotifier
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import UNDELIVERED_TYPE, MessageRepository, undelivered_parts
from app.repositories.outbox import OUTBOX_TYPE_SLACK_REPORT, OutboxRepository

log = structlog.get_logger(__name__)

NOTE_MAX_LENGTH = 2000

# Argentina has no DST: a fixed offset avoids depending on tzdata.
_LOCAL_TZ = timezone(timedelta(hours=-3))

# Slack truncates long messages; one thread reply stays under this.
_REPLY_MAX_CHARS = 3500

# Slack refuses a section over 3000 chars; room for the quote marks.
_NOTE_BLOCK_MAX = 2800

# A long phone is masked in two passes ("[tel][num]"): show it as one.
_PHONE_TAIL = re.compile(r"\[tel\](?:[\s\-]*\[num\])+")

_MEDIA_LABELS = {
    "image": "[foto]",
    "pdf": "[pdf]",
    "audio": "[audio]",
    "document": "[documento]",
    "video": "[video]",
    "sticker": "[sticker]",
}


async def create(
    session: AsyncSession,
    conversation: Conversation,
    *,
    note: str | None,
    operator_id: uuid.UUID | None,
    reported_by: str | None,
) -> AgentReport:
    """Freeze the conversation into a report and enqueue its Slack delivery,
    in the caller's transaction."""
    dossier = await ConversationRepository(session).get_dossier(conversation.id)
    messages = await MessageRepository(session).list_for_conversation(conversation.id)
    tenant = await session.get(Tenant, conversation.tenant_id)
    # Who wrote each human message (ADR 0085), named as the panel names them.
    author_ids = {m.operator_id for m in messages if m.operator_id is not None}
    authors = (
        dict(
            (
                await session.execute(
                    select(Operator.id, Operator.display_name).where(Operator.id.in_(author_ids))
                )
            ).all()
        )
        if author_ids
        else {}
    )
    request = dossier.request if dossier is not None else None
    snapshot = {
        "tenant_name": tenant.name if tenant is not None else None,
        "sede_name": dossier.sede_name if dossier is not None else None,
        "state": conversation.state,
        "reported_by": reported_by,
        "request": (
            {
                "status": request.status,
                "kind": request.kind,
                "slots": request.slots or {},
                "needed": list(request.needed or []),
            }
            if request is not None
            else None
        ),
        "messages": [
            {
                "direction": m.direction,
                "source": m.source,
                "author": authors.get(m.operator_id) if m.operator_id else None,
                "type": m.type,
                "content": m.content,
                "created_at": m.created_at.isoformat(),
            }
            for m in messages
        ],
        # Already masked when stored (turn_debug redacts digit runs).
        "llm_turns": [
            {
                "inbound_message_id": str(row.inbound_message_id),
                "created_at": row.created_at.isoformat(),
                "patient_text": row.patient_text,
                "haiku": row.haiku,
                "jev": row.jev,
            }
            for row in (dossier.llm_turns if dossier is not None else [])
        ],
    }
    clean_note = (note or "").strip()[:NOTE_MAX_LENGTH] or None
    report = AgentReport(
        tenant_id=conversation.tenant_id,
        conversation_id=conversation.id,
        operator_id=operator_id,
        note=clean_note,
        snapshot=snapshot,
    )
    session.add(report)
    await session.flush()
    await OutboxRepository(session).enqueue(OUTBOX_TYPE_SLACK_REPORT, {"report_id": str(report.id)})
    return report


async def deliver(
    sessionmaker: async_sessionmaker[AsyncSession],
    slack: SlackNotifier,
    settings: Settings,
    report_id: uuid.UUID,
) -> None:
    """Post one report to Slack: the summary once (its `ts` is saved before
    the thread), then the transcript in the thread. A retry after the summary
    went out only re-posts the thread."""
    logger = log.bind(report_id=str(report_id))
    if not slack.enabled(SlackChannel.REPORTS):
        logger.info("slack.disabled", channel=SlackChannel.REPORTS.value)
        return
    async with sessionmaker() as session:
        report = await session.get(AgentReport, report_id)
        if report is None:
            logger.warning("agent_report.missing")
            return
        snapshot, note, ts = dict(report.snapshot), report.note, report.slack_ts
        conversation_id = report.conversation_id

    if ts is None:
        text, blocks = _summary(snapshot, note, conversation_id, settings)
        ts = await slack.post(SlackChannel.REPORTS, text, blocks=blocks)
        async with sessionmaker() as session, session.begin():
            report = await session.get(AgentReport, report_id)
            if report is not None:
                report.slack_ts = ts
    for chunk in _transcript_chunks(snapshot.get("messages") or []):
        await slack.reply(SlackChannel.REPORTS, ts, chunk)
    logger.info("agent_report.delivered", slack_ts=ts)


def _summary(
    snapshot: dict, note: str | None, conversation_id: uuid.UUID, settings: Settings
) -> tuple[str, list[dict]]:
    where = " / ".join(p for p in (snapshot.get("tenant_name"), snapshot.get("sede_name")) if p)
    title = f"[{settings.environment}] Reporte del agente" + (f" · {where}" if where else "")
    fields = [
        f"*Estado:* {_escape(snapshot.get('state') or '—')}",
        f"*Reportó:* {_escape(snapshot.get('reported_by') or 'token de administración')}",
        f"*Mensajes:* {len(snapshot.get('messages') or [])}",
    ]
    note_text = _escape(_mask(note)) if note else "_sin nota_"
    # Masking and escaping grow the text; a section over 3000 chars is `invalid_blocks`.
    if len(note_text) > _NOTE_BLOCK_MAX:
        note_text = note_text[: _NOTE_BLOCK_MAX - 1].rsplit(" ", 1)[0] + "…"
    blocks: list[dict] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*{_escape(title)}*"}},
        {"type": "section", "fields": [{"type": "mrkdwn", "text": f} for f in fields]},
        {"type": "section", "text": {"type": "mrkdwn", "text": _quote(note_text)}},
    ]
    context = f"Conversación `{conversation_id}` · transcripción en el hilo"
    if settings.admin_ui_public_url:
        link = f"{settings.admin_ui_public_url.rstrip('/')}/#/conversaciones/{conversation_id}"
        context = f"<{link}|Abrir en la consola> · {context}"
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": context}]})
    return title, blocks


def _transcript_chunks(messages: list[dict]) -> list[str]:
    """The conversation as thread replies, masked, each under Slack's limit."""
    header = f"Conversación ({len(messages)} mensajes; teléfonos y números enmascarados):"
    lines = [_transcript_line(m) for m in messages] or ["_sin mensajes_"]
    chunks: list[str] = []
    current = header
    for line in lines:
        line = line[:_REPLY_MAX_CHARS]
        if len(current) + 1 + len(line) > _REPLY_MAX_CHARS:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}"
    chunks.append(current)
    return chunks


def _transcript_line(message: dict) -> str:
    if message.get("direction") == "in":
        who = "🧑 Paciente"
    elif message.get("source") == "human":
        who = f"👤 {message.get('author') or 'Operador'}"
    else:
        who = "🤖 Agente"
    kind = message.get("type") or "text"
    content = (message.get("content") or "").strip()
    reason = None
    if kind == UNDELIVERED_TYPE:  # JSON {text, reason} (ADR 0093)
        text, reason = undelivered_parts(content)
        content = (text or "").strip()
    body = _mask(content) if content else ""
    label = _MEDIA_LABELS.get(kind)
    if kind == UNDELIVERED_TYPE:
        body = f"[no le llegó: {_mask(reason or 'sin motivo')}] {body}".strip()
    elif label:
        body = f"{label} {body}".strip()
    elif kind == "tap":
        body = f"[tocó] {body}"
    return f"`{_clock(message.get('created_at'))}` *{who}:* {_escape(body) or '—'}"


def _mask(text: str) -> str:
    """Phones as `[tel]`, every other digit run as `[num]`."""
    return _PHONE_TAIL.sub("[tel]", mask_digit_runs(mask_sensitive(text)))


def _clock(value: str | None) -> str:
    if not value:
        return "--:--"
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return "--:--"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(_LOCAL_TZ).strftime("%d/%m %H:%M")


def _escape(text: str) -> str:
    """Slack mrkdwn control characters (its docs: escape only these three)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines() or [""])
