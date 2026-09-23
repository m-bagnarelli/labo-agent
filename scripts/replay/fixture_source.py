"""Fixture mode: replays authored conversations, no database required at all.

Fixtures live in `scripts/replay/fixtures/conversation_*.json`. They ship
with the tool, mirroring `mostrador-implementation-plan.md` §4's reference
conversations plus later phase checks (see each file's `"description"`):

- `conversation_01_hours_wilde_photo.json` — FAQ, then the happy photo path,
  a mid-DNI deviation, confirmation.
- `conversation_02_real_no_order_adn.json` — the *real* staging thread the
  plan quotes verbatim ("no tengo orden, es para un adn... x mi cuenta"):
  the one with a phone number, not a hypothetical.
- `conversation_03_correction_sede.json` — sede+DNI stated up front, asked
  again anyway (today's known gap; Phase 2 is the fix), then a correction.
- `conversation_05_return_control.json` — Phase 6: take/return after
  ConfirmList; resume READY, re-issue confirmation, then write.

None of the three is a verbatim database export — staging is unreachable
from this environment and no export was provided (see the ADR). Each fixture
says so in `"source"`, and every `old_reply` is either a literal fixed string
this project's own code emits deterministically (traceable to the exact
constant in `app/services/inbound.py`) or `null` with an `"old_reply_note"`
explaining why it is not reproducible offline (almost always: it depends on
the real LLM, and this run used `--llm off`). Never an invented quote.

Phone numbers are redacted at the source: `wa_phone_redacted` is a fixed
placeholder, never a real WhatsApp id.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from app.domain.tenant import Tenant as TenantConfig

from .models import OldReply, ReplayTurn

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@dataclass(frozen=True)
class ConversationFixture:
    conversation_id: str
    tenant_slug: str
    tenant_config: TenantConfig
    wa_phone_redacted: str
    description: str
    source: str
    turns: list[ReplayTurn]
    old_replies: dict[str, OldReply]
    final_old_state: str | None


def list_fixture_files() -> list[Path]:
    return sorted(FIXTURES_DIR.glob("conversation_*.json"))


def load_fixture(path: Path) -> ConversationFixture:
    raw = json.loads(path.read_text(encoding="utf-8"))
    tenant_config = TenantConfig.model_validate(raw["tenant"])
    turns: list[ReplayTurn] = []
    old_replies: dict[str, OldReply] = {}

    for raw_turn in raw["turns"]:
        wa_message_id = raw_turn["wa_message_id"]
        turns.append(
            ReplayTurn(
                type=raw_turn["type"],
                text=raw_turn.get("text"),
                media_id=raw_turn.get("media_id"),
                wa_message_id=wa_message_id,
            )
        )
        old_replies[wa_message_id] = OldReply(
            text=raw_turn.get("old_reply"), note=raw_turn.get("old_reply_note")
        )
        stub_extraction = raw_turn.get("stub_extraction")
        if raw_turn["type"] == "image" and stub_extraction is not None:
            outcome_id = f"{wa_message_id}::extraction_outcome"
            turns.append(
                ReplayTurn(
                    type="extraction_outcome",
                    wa_message_id=outcome_id,
                    order_extraction=stub_extraction,
                )
            )
            old_replies[outcome_id] = OldReply(
                text=raw_turn.get("extraction_old_reply"),
                note=raw_turn.get("extraction_old_reply_note"),
            )

    return ConversationFixture(
        conversation_id=raw["id"],
        tenant_slug=tenant_config.id,
        tenant_config=tenant_config,
        wa_phone_redacted=raw.get("wa_phone_redacted", "(unknown)"),
        description=raw.get("description", ""),
        source=raw.get("source", "authored"),
        turns=turns,
        old_replies=old_replies,
        final_old_state=raw.get("final_old_state"),
    )


def load_all_fixtures() -> list[ConversationFixture]:
    return [load_fixture(path) for path in list_fixture_files()]
