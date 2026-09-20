"""Turn acts into the sentence the patient reads.

ADR 0043: Haiku composes from a `ReplyBrief`. This module does not own
wording — it calls `compose_reply` and appends inherited sheet/hours strings
(`cite_verbatim`) unchanged. Empty compose is a failed speak (the caller
derives). Injection copy stays in `security.py` / inbound, not here.
"""

from __future__ import annotations

from app.domain.reply import ReplyBrief
from app.domain.tenant import Tenant as TenantConfig
from app.services.compose import compose_reply


async def render(
    acts: tuple | list,
    tenant: TenantConfig | None,
    *,
    llm=None,
    history: list[dict] | None = None,
    conversation_id: str | None = None,
    brief: ReplyBrief | None = None,
) -> str:
    """Compose one WhatsApp message, then append inherited strings.

    `acts` is accepted so the inbound call site stays the same; wording comes
    from `brief`, never from a template keyed on the act.
    """
    del acts  # policy already folded the acts into the brief
    if brief is None:
        return ""
    composed = await compose_reply(
        brief,
        tenant,
        llm=llm,
        history=history,
        conversation_id=conversation_id,
    )
    if not composed:
        return ""
    extra = [blob.strip() for blob in brief.cite_verbatim if blob and blob.strip()]
    if extra:
        return composed + "\n\n" + "\n\n".join(extra)
    return composed
