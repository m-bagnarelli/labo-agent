"""Phase 4 `Brain`: the turn pipeline that calls `decide()`.

Phase 3's `TodayDecideBrain` reached into `InboundService._decide`. That
method now *is* interpret → capture (already called here) →
`app.services.turn.decide()` → `app.services.render.render()` → `_Decision`.
This adapter is the seam the CLI wires so `--fixture --llm off` runs that
policy, not a copy of it.

Wiring (stubs, forbidden sessionmaker, shadowed order reads) is unchanged
and still lives in `brain_today.py` — only the name of the brain the engine
sees changes.
"""

from .brain_today import ReplayOrderStore, TodayDecideBrain, build_inbound_service

__all__ = ["Phase4DecideBrain", "ReplayOrderStore", "build_inbound_service"]


class Phase4DecideBrain(TodayDecideBrain):
    """Replay brain for ADR 0033. See the module docstring."""
