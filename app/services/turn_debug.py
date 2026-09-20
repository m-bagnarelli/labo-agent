"""Persist Haiku/Jev prompts for the operator dossier (ADR 0039).

Never raises into the inbound pipeline: a debug write must not fail a patient
reply. Digit runs in ``patient_text`` are redacted with the same helper Jev
uses before the TypeSafe call. Model JSON (Jev scores, Haiku intent/acts) is
stored as-is so probabilities stay floats. The Authorization header never
lands here.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.providers.llm import converse_prompt_text, interpret_prompt_text
from app.providers.typesafe import redact_digit_runs
from app.repositories.turn_debug import TurnDebugRepository

log = structlog.get_logger(__name__)

_MAX_CHARS = 24_000


def clip_debug_text(text: str | None) -> str | None:
    if text is None:
        return None
    if len(text) <= _MAX_CHARS:
        return text
    return text[:_MAX_CHARS] + "\n…[truncated]"


def redact_debug_text(text: str | None) -> str | None:
    if text is None:
        return None
    return clip_debug_text(redact_digit_runs(text))


def dump_debug_json(value: Any) -> str:
    """Serialize model JSON without walking digit runs.

    Never pass this through ``redact_digit_runs``: that turned ``0.54``
    into ``[num].[num]`` and the dossier parsed every Jev score as 0.
    ``patient_text`` (and Haiku prompts that embed it) are the fields
    that carry ``[num]``.
    """
    return clip_debug_text(json.dumps(value, ensure_ascii=False, indent=2, default=str)) or ""


def haiku_payload(
    *,
    system: str | None,
    history: list[dict],
    user_message: str,
    proposal: Any | None,
    status: str,
    reason: str | None = None,
) -> dict:
    prompt = None
    if system is not None:
        prompt = redact_debug_text(interpret_prompt_text(system, history, user_message))
    response = None
    if proposal is not None and hasattr(proposal, "model_dump"):
        response = dump_debug_json(proposal.model_dump(mode="json"))
    elif isinstance(proposal, str):
        response = clip_debug_text(proposal)
    return {
        "status": status,
        "call": "interpret_turn",
        "prompt": prompt,
        "response": response,
        "reason": reason,
    }


def jev_payload(
    *,
    status: str,
    prompt: dict | None = None,
    result: Any | None = None,
    error: str | None = None,
) -> dict:
    response = None
    choice = None
    confidence = None
    probabilities = None
    no_order = None
    if result is not None:
        scores = {
            "choice": result.intent_choice,
            "probabilities": result.intent_probabilities,
            "confidence": result.intent_confidence,
            "no_order": result.no_order_probability,
        }
        response = dump_debug_json(scores)
        choice = result.intent_choice
        confidence = result.intent_confidence
        probabilities = result.intent_probabilities
        no_order = result.no_order_probability
    return {
        "status": status,
        "prompt": dump_debug_json(prompt) if prompt is not None else None,
        "response": response,
        "choice": choice,
        "confidence": confidence,
        "probabilities": probabilities,
        "no_order": no_order,
        "error": clip_debug_text(error),
    }


def render_payload(
    *, status: str, prompt: str, response: Any | None, error: str | None = None
) -> dict:
    dumped = None
    if response is not None and hasattr(response, "model_dump"):
        dumped = dump_debug_json(response.model_dump(mode="json"))
    elif isinstance(response, str):
        dumped = clip_debug_text(response)
    return {
        "status": status,
        "call": "converse",
        "prompt": redact_debug_text(prompt),
        "response": dumped,
        "error": clip_debug_text(error),
    }


async def persist_open_turn(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    conversation_id: uuid.UUID,
    inbound_message_id: uuid.UUID,
    patient_text: str | None,
    haiku: dict,
    jev: dict,
) -> None:
    try:
        async with sessionmaker() as session, session.begin():
            await TurnDebugRepository(session).insert(
                conversation_id=conversation_id,
                inbound_message_id=inbound_message_id,
                patient_text=redact_debug_text(patient_text),
                haiku=haiku,
                jev=jev,
            )
    except Exception as exc:  # noqa: BLE001 — debug must never fail the patient
        log.warning("turn_debug.insert_failed", error=repr(exc))


async def persist_haiku_render(
    sessionmaker: async_sessionmaker[AsyncSession],
    inbound_message_id: uuid.UUID,
    payload: dict,
) -> None:
    try:
        async with sessionmaker() as session, session.begin():
            await TurnDebugRepository(session).patch_haiku_render(inbound_message_id, payload)
    except Exception as exc:  # noqa: BLE001
        log.warning("turn_debug.render_failed", error=repr(exc))


async def persist_jev(
    sessionmaker: async_sessionmaker[AsyncSession],
    inbound_message_id: uuid.UUID,
    payload: dict,
) -> None:
    try:
        async with sessionmaker() as session, session.begin():
            await TurnDebugRepository(session).patch_jev(inbound_message_id, payload)
    except Exception as exc:  # noqa: BLE001
        log.warning("turn_debug.jev_failed", error=repr(exc))


class RecordingLLM:
    """Forwards to the real LLM; records `converse` for the dossier.

    `interpret_turn` is recorded by inbound before `_decide`. Only small-talk
    phrasing goes through `converse`.
    """

    def __init__(
        self,
        inner: object,
        persist: Callable[[dict], Awaitable[None]],
    ):
        self._inner = inner
        self._persist = persist

    async def converse(self, system: str, history: list[dict], user_message: str, **kwargs):
        prompt = converse_prompt_text(system, history, user_message)
        try:
            reply = await self._inner.converse(system, history, user_message, **kwargs)
        except Exception as exc:
            await self._persist(
                render_payload(status="error", prompt=prompt, response=None, error=repr(exc))
            )
            raise
        await self._persist(render_payload(status="ok", prompt=prompt, response=reply))
        return reply

    def __getattr__(self, name: str):
        return getattr(self._inner, name)
