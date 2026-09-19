"""The `--llm live|cached|off` seam.

`InboundService._decide`'s reachable code reaches its LLM through three
methods: `interpret_turn` (the structured turn read, `_maybe_interpret_turn`,
ADR 0030), `converse` (general chat, `_decide_text`), and
`classify_deviation` (mid-step questions, `_answer_deviation`). Anything
with those three async methods, returning `TurnProposal` / `LLMReply` /
`DeviationReply`-shaped objects, can stand in — `StubLLM` below is replay's
one implementation, covering both `off` and `cached`.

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

import structlog

from app.domain.tenant import Tenant as TenantConfig
from app.domain.turn import ProposedAction, TurnEntities, TurnIntent, TurnProposal
from app.providers.knowledge import normalize
from app.providers.llm import DeviationReply, LLMReply

log = structlog.get_logger(__name__)

# A handful of topics with nothing to do with a laboratory — enough to
# exercise the fuera_de_alcance branch offline without a model. Not meant to
# be exhaustive; --llm live is the fidelity escape hatch.
_OFF_TOPIC_HINTS = ("clima", "futbol", "dolar", "partido", "elecciones", "pelicula")
_HUMAN_HINTS = ("hablar con alguien", "una persona", "un humano", "un operador", "quiero hablar")


# A neutral TurnProposal: no intent read, no entities, no action proposed.
# `_interpreter_reads_no_order` (has_order is False) is the only thing
# `_decide` consults from a proposal today, and this never sets it — the
# stub takes no position rather than a wrong one. Constructed fresh per call
# (Pydantic models are mutable enough to not share by accident, but there is
# no reason to risk it).
def _neutral_turn_proposal() -> TurnProposal:
    return TurnProposal(
        intent=TurnIntent.OTHER, entities=TurnEntities(), proposed_action=ProposedAction.NONE
    )


class StubLLM:
    """Deterministic, offline stand-in for `LLMProvider`. Backs both
    `--llm off` (the default, `cache=None`) and `--llm cached` (`cache` is
    the parsed `--proposals-cache` file, `strict=True`).

    Cache-miss behaviour is the only difference between the two modes: `off`
    silently falls back to a small keyword heuristic (`converse`) or a
    neutral stub (`interpret_turn`, `classify_deviation`); `cached` does the
    same but logs `replay.llm_cache_miss` first, so a cache built for one
    conversation and reused for another shows exactly which turns it does
    not cover, instead of silently degrading to the same fallback with no
    signal that it happened.

    Neither mode is good enough to match what Haiku actually said in a real
    historical turn — that gap is exactly what `--llm live` is for. Fixture
    turns whose ground truth depends on it are marked `old_reply: null` with
    a note (see `fixture_source.py`), and the summary counts them "unknown".

    Cache file shape (`--proposals-cache`), one entry per turn that has one,
    any subset of the three kinds present::

        {
          "<wa_message_id>": {
            "interpret_turn": {"intent": "...", "entities": {...}, "proposed_action": "..."},
            "converse": {"intent": "...", "insurer_mention": null, "reply_text": "..."},
            "classify_deviation": {"deviation_kind": "pregunta", "reply_text": "..."}
          }
        }
    """

    def __init__(
        self,
        tenant: TenantConfig | None = None,
        cache: dict[str, dict] | None = None,
        strict: bool = False,
    ):
        self._tenant = tenant
        self._cache = cache or {}
        self._strict = strict
        # Set by the caller (TodayDecideBrain.decide) before each turn, so a
        # cache lookup can be attributed to the right wa_message_id without
        # changing these methods' signatures — they must match LLMProvider's.
        self.current_wa_message_id: str | None = None

    def _lookup(self, kind: str) -> dict | None:
        entry = (self._cache.get(self.current_wa_message_id or "") or {}).get(kind)
        if entry is not None:
            return entry
        if self._strict and self._cache:
            log.warning(
                "replay.llm_cache_miss", wa_message_id=self.current_wa_message_id, kind=kind
            )
        return None

    async def interpret_turn(
        self,
        system: str,
        history: list[dict],
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> TurnProposal:
        entry = self._lookup("interpret_turn")
        if entry is not None:
            return TurnProposal(
                intent=entry["intent"],
                entities=TurnEntities.model_validate(entry.get("entities") or {}),
                proposed_action=entry.get("proposed_action", ProposedAction.NONE.value),
            )
        return _neutral_turn_proposal()

    async def converse(
        self,
        system: str,
        history: list[dict],
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> LLMReply:
        entry = self._lookup("converse")
        if entry is not None:
            return LLMReply(
                intent=entry["intent"],
                insurer_mention=entry.get("insurer_mention"),
                reply_text=entry["reply_text"],
            )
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
        entry = self._lookup("classify_deviation")
        if entry is not None:
            return DeviationReply(
                kind=entry["deviation_kind"], reply_text=entry.get("reply_text", "")
            )
        # The stub never answers a mid-step deviation on its own — that is
        # `_answer_deviation`'s own "unavailable" path (see its docstring:
        # every failure here degrades to exactly the flow's pre-existing
        # behaviour, never worse). --llm live is required to see one answered.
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


def _load_cache(path: Path | None) -> dict[str, dict]:
    if path is None:
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def build_llm(mode: str, *, tenant: TenantConfig | None, proposals_cache: Path | None):
    """`mode` is one of "off" | "cached" | "live". Live constructs the real
    `LLMProvider` from `Settings` (requires `ANTHROPIC_API_KEY`) — the one
    path in this module that makes a network call, and only for text turns
    (`interpret_turn` / `converse` / `classify_deviation`), never vision."""
    if mode == "off":
        return StubLLM(tenant, cache=_load_cache(proposals_cache), strict=False)
    if mode == "cached":
        return StubLLM(tenant, cache=_load_cache(proposals_cache), strict=True)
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
