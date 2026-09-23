"""Phase 4 `Brain`: today's inbound I/O wrapping `turn.decide` + `render`.

The Phase 3 harness (`TodayDecideBrain`) already called
`InboundService._decide` / `_route_extraction` / `_capture_turn`. Those
methods now *are* the Phase 4 pipeline (interpret → capture → decide →
render), so the same wiring runs `app.services.turn.decide` without a second
copy of the I/O. This module names that fact: `__main__.py` constructs a
`DecideBrain`, which is the `Brain` adapter the Phase 3 tool asked for.

`TodayDecideBrain` is kept as an alias so a command that imported it still
works; it is the same class.
"""

from __future__ import annotations

from .brain_today import TodayDecideBrain, build_inbound_service

# The adapter. Same instance shape as Phase 3: one InboundService (stubs for
# every side effect) plus the in-memory order store `_route_extraction` reads.
DecideBrain = TodayDecideBrain

__all__ = ["DecideBrain", "TodayDecideBrain", "build_inbound_service"]
