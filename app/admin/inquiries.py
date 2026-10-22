"""What the patient asked about, from the agent's tool calls (ADR 0080 amendment).

Many conversations never become a request: opening hours, whether an insurer
is taken, whether a study is done. The dossier lists those questions from the
per-turn record (`turn_debug.haiku.transcript`, ADR 0061) so the operator sees
the conversation at a glance. Only what a tool answered is known: a price
question shows which studies got a particular price (ADR 0096); the amounts
are in the thread.

Structured on purpose: the panel words each item.
"""

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel

# Enough for a glance; the thread has the rest. The input is already the latest turns
# (`TurnDebugRepository.list_for_conversation`), so an old visit rarely shows.
MAX_INQUIRIES = 12


class InquiryOut(BaseModel):
    kind: Literal["hours", "coverage", "study", "price", "hand_off"]
    # hours: the sedes asked about (empty: all of them), the day, the studies.
    # price: the studies asked about.
    sedes: list[str] = []
    weekday: str | None = None
    practices: list[str] = []
    # coverage: the insurer as the sheet names it, or as asked when no row matched.
    insurer: str | None = None
    # coverage: whether the sheet takes it (None: several fit, the patient picks).
    accepted: bool | None = None
    # coverage / study: the study as the nomenclator names it, or as asked.
    practice: str | None = None
    # study (and coverage with one): whether we do it.
    practice_known: bool | None = None
    # coverage with a study: covered | conditioned | unknown.
    verdict: str | None = None
    # price: the studies that got a particular price; the rest went to the front desk.
    priced: list[str] = []
    # hand_off: why the bot passed it to a person, as the bot wrote it (digits masked).
    reason: str | None = None


def inquiries_from_turns(payloads: Iterable[dict]) -> list[InquiryOut]:
    """Each distinct question, in the order first asked. `payloads` are
    `turn_debug.haiku` rows oldest first; a photo turn's `followups` count too."""
    seen: set[tuple] = set()
    out: list[InquiryOut] = []
    for payload in payloads:
        for turn in [payload, *(payload.get("followups") or [])]:
            if not isinstance(turn, dict) or turn.get("engine") != "desk":
                continue
            for step in turn.get("transcript") or []:
                for call in step.get("tools") or []:
                    item = _inquiry(call)
                    if item is None:
                        continue
                    key = _key(item)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append(item)
    return out[-MAX_INQUIRIES:]


def _inquiry(call: dict) -> InquiryOut | None:
    if call.get("error"):
        return None
    name = call.get("name")
    args = call.get("input") or {}
    result = call.get("result") or {}
    if not isinstance(args, dict) or not isinstance(result, dict) or not result.get("ok"):
        return None
    if name == "opening_hours":
        return InquiryOut(
            kind="hours",
            sedes=[str(s) for s in result.get("sedes") or []] if args.get("sede") else [],
            weekday=args.get("weekday"),
            practices=[str(p) for p in args.get("practices") or []],
        )
    if name == "lookup_coverage":
        practice = result.get("practice") or args.get("practice")
        if not args.get("insurer"):
            return InquiryOut(
                kind="study", practice=practice, practice_known=result.get("practice_known")
            )
        return InquiryOut(
            kind="coverage",
            insurer=result.get("insurer") or args.get("insurer"),
            accepted=result.get("accepted"),
            practice=practice,
            practice_known=result.get("practice_known") if practice else None,
            verdict=result.get("practice_verdict"),
        )
    if name == "lookup_price":
        return InquiryOut(
            kind="price",
            practices=[str(p) for p in args.get("practices") or []],
            priced=[str(p) for p in result.get("priced") or []],
        )
    if name == "hand_off":
        reason = str(args.get("reason") or "").strip()
        return InquiryOut(kind="hand_off", reason=reason or None)
    return None


def _key(item: InquiryOut) -> tuple:
    if item.kind == "price":
        return ("price", tuple(p.lower() for p in item.practices))
    if item.kind == "hours":
        return ("hours", tuple(item.sedes), item.weekday, tuple(p.lower() for p in item.practices))
    if item.kind == "hand_off":
        return ("hand_off", (item.reason or "").lower())
    return (item.kind, (item.insurer or "").lower(), (item.practice or "").lower())
