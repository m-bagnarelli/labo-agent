"""Haiku writes the WhatsApp line from a code-owned ReplyBrief (ADR 0043 / 0044).

Does not pick FSM transitions, does not call LabWin. Empty or thrown compose
is a failed speak — the caller derives (never silence).
"""

from __future__ import annotations

import structlog

from app.domain.reply import ReplyBrief
from app.domain.tenant import Tenant as TenantConfig
from app.prompts.compose import build_compose_prompt

log = structlog.get_logger(__name__)


async def compose_reply(
    brief: ReplyBrief,
    tenant: TenantConfig | None,
    *,
    llm=None,
    history: list[dict] | None = None,
    conversation_id: str | None = None,
) -> str:
    """Return the composed WhatsApp text, or empty if the model cannot speak."""
    if llm is None or tenant is None:
        log.warning("compose_reply.unavailable", reason="llm_or_tenant_missing")
        return ""
    system = build_compose_prompt(tenant)
    user = (
        "Mensaje de este paciente:\n"
        f"{brief.patient_text!r}\n\n"
        "Ficha de hechos (solo esto es verdad; no inventes lo que falte):\n"
        f"{brief.as_facts_json()}"
    )
    try:
        proposal = await llm.converse(
            system,
            history or [],
            user,
            conversation_id=conversation_id,
            tenant_id=tenant.id,
        )
    except Exception as exc:  # noqa: BLE001 — phrasing failure is a handoff, not silence
        log.warning("compose_reply.failed", error=repr(exc))
        return ""
    return (proposal.reply_text or "").strip()
