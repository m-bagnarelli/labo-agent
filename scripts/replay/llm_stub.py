"""The `--llm live|cached|off` seam.

`InboundService._decide` reaches its LLM through two methods —
`converse` (general chat, `_decide_text`) and `classify_deviation`
(mid-step questions, `_answer_deviation`) — and needs nothing else from it.
Anything with those two async methods, returning `LLMReply` /
`DeviationReply`-shaped objects, can stand in.

Vision (`extract_order`) is not part of this seam on purpose: replay never
re-runs Sonnet against a photo. The order's own extraction is read from the
order row (DB mode) or from the fixture's `stub_extraction` (fixture mode) —
see `db_source.py` / `fixture_source.py`. Re-running vision offline would
also cost a real API call per photo in every historical conversation, which
is not what a `--llm off`-by-default tool should ever do implicitly.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.domain.tenant import Tenant as TenantConfig
from app.providers.knowledge import normalize
from app.providers.llm import DeviationReply, LLMReply

# A handful of topics with nothing to do with a laboratory — enough to
# exercise the fuera_de_alcance branch offline without a model. Not meant to
# be exhaustive; --llm live is the fidelity escape hatch.
_OFF_TOPIC_HINTS = ("clima", "futbol", "dolar", "partido", "elecciones", "pelicula")
_HUMAN_HINTS = ("hablar con alguien", "una persona", "un humano", "un operador", "quiero hablar")


class StubLLM:
    """Deterministic, offline stand-in for `LLMProvider` (`--llm off`,
    the default).

    Small keyword rules, not a model: good enough to keep `_decide_text`
    and `_answer_deviation` exercising real code paths without a network
    call, not good enough to match what Haiku actually said in a historical
    conversation — that gap is exactly what `--llm live` is for, and the
    replay output says so explicitly when a turn went through this stub
    (see `engine.py`'s `llm_stubbed` flag on `_decide_text` turns).
    """

    def __init__(self, tenant: TenantConfig | None = None):
        self._tenant = tenant

    async def converse(
        self,
        system: str,
        history: list[dict],
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> LLMReply:
        query = normalize(user_message)
        if any(hint in query for hint in _HUMAN_HINTS):
            return LLMReply(intent="pedir_humano", insurer_mention=None, reply_text="")
        if any(hint in query for hint in _OFF_TOPIC_HINTS):
            return LLMReply(
                intent="fuera_de_alcance",
                insurer_mention=None,
                reply_text=(
                    "Con eso no te puedo ayudar. Sí puedo responderte sobre horarios, sedes, "
                    "obras sociales y órdenes de análisis."
                ),
            )
        sede_hint = self._sede_hours_reply(query)
        if sede_hint is not None:
            return LLMReply(intent="consulta_general", insurer_mention=None, reply_text=sede_hint)
        return LLMReply(
            intent="consulta_general",
            insurer_mention=None,
            reply_text=(
                "[réplica de --llm off — sin llamada real al modelo] "
                "Puedo ayudarte con horarios, sedes, obras sociales y órdenes de análisis."
            ),
        )

    async def classify_deviation(
        self,
        system: str,
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> DeviationReply:
        # The stub never answers a mid-step deviation — that is `_decide`'s
        # own "unavailable" path (see `_answer_deviation`'s docstring: every
        # failure here degrades to exactly the flow's pre-existing behaviour,
        # never worse). --llm live is required to see a deviation answered.
        return DeviationReply(kind="otro", reply_text="")

    def _sede_hours_reply(self, query: str) -> str | None:
        if self._tenant is None or ("hora" not in query and "horario" not in query):
            return None
        for sede in self._tenant.sedes:
            tokens = normalize(sede.name).split()
            if any(token in query for token in tokens if len(token) > 3):
                hours = sede.opening_hours or "(horario pendiente de carga)"
                return f"Atendemos en {sede.name} en el horario de {hours}."
        return None


class CachedLLM:
    """`--llm cached`: replays `LLMReply`/`DeviationReply` recorded ahead of
    time in a JSON file, keyed by `wa_message_id`, falling back to `StubLLM`
    for any turn missing from the cache.

    There is nowhere to read a cache *from* yet: `turn.proposal` (the
    Phase 1 structured read of every text turn) is not logged anywhere
    persistent in today's code (grep confirms it — see the Phase 3 ADR).
    This mode exists so that the day it is, `--proposals-cache` only needs a
    dump of those log lines in this shape, not a new flag or a new code path
    here.

    Cache file shape::

        {
          "<wa_message_id>": {"kind": "converse", "intent": ..., "insurer_mention": ..., "reply_text": ...},
          "<wa_message_id>": {"kind": "classify_deviation", "kind_": ..., "reply_text": ...}
        }
    """

    def __init__(self, cache_path: Path | None, tenant: TenantConfig | None = None):
        self._entries: dict[str, dict] = {}
        if cache_path is not None:
            self._entries = json.loads(cache_path.read_text(encoding="utf-8"))
        self._fallback = StubLLM(tenant)
        # Set by the engine before each call so a cache hit/miss can be
        # attributed to the right wa_message_id without changing this
        # class's method signatures (they must match LLMProvider's).
        self.current_wa_message_id: str | None = None
        self.last_call_was_cached = False

    async def converse(self, system, history, user_message, conversation_id=None, tenant_id=None):
        entry = self._entries.get(self.current_wa_message_id or "")
        if entry is not None and entry.get("kind") == "converse":
            self.last_call_was_cached = True
            return LLMReply(
                intent=entry["intent"],
                insurer_mention=entry.get("insurer_mention"),
                reply_text=entry["reply_text"],
            )
        self.last_call_was_cached = False
        return await self._fallback.converse(
            system, history, user_message, conversation_id, tenant_id
        )

    async def classify_deviation(self, system, user_message, conversation_id=None, tenant_id=None):
        entry = self._entries.get(self.current_wa_message_id or "")
        if entry is not None and entry.get("kind") == "classify_deviation":
            self.last_call_was_cached = True
            return DeviationReply(kind=entry["kind_"], reply_text=entry["reply_text"])
        self.last_call_was_cached = False
        return await self._fallback.classify_deviation(
            system, user_message, conversation_id, tenant_id
        )


def build_llm(mode: str, *, tenant: TenantConfig | None, proposals_cache: Path | None):
    """`mode` is one of "off" | "cached" | "live". Live constructs the real
    `LLMProvider` from `Settings` (requires `ANTHROPIC_API_KEY`) — the one
    path in this module that makes a network call, and only for text turns
    (`converse` / `classify_deviation`), never vision."""
    if mode == "off":
        return StubLLM(tenant)
    if mode == "cached":
        return CachedLLM(proposals_cache, tenant)
    if mode == "live":
        from app.config import get_settings
        from app.providers.llm import LLMProvider

        settings = get_settings()
        if not settings.anthropic_api_key:
            raise SystemExit("--llm live requires ANTHROPIC_API_KEY in the environment/.env")
        return LLMProvider(
            api_key=settings.anthropic_api_key,
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise SystemExit(f"unknown --llm mode: {mode!r} (expected live|cached|off)")
