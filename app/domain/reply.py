"""Facts packet for the patient-facing WhatsApp line (ADR 0043).

`decide()` owns what is true this turn. `compose_reply` writes the sentence.
Nothing here is a Spanish template: labels are machine ids, inherited sheet
text lives in `cite_verbatim` for code to append unchanged.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field

CoverageVerdict = Literal["accepted", "covered", "conditioned", "unknown", "rejected"]


class HoursFact(BaseModel):
    """One sede's inherited opening-hours string. Empty `hours` means missing."""

    sede_name: str
    hours: str = ""


class ReplyBrief(BaseModel):
    """Typed facts. No patient-facing sentences.

    `act` is the primary job this turn; `extra_acts` is a follow-up (a mid-step
    FAQ plus the pending slot question). `cite_verbatim` is appended by code
    after compose — the model must not copy or rewrite those strings.
    `first_touch` is the first desk WhatsApp of an INICIO text thread; otherwise
    compose must not greet again.
    """

    act: str
    extra_acts: list[str] = Field(default_factory=list)
    patient_text: str | None = None

    insurer: str | None = None
    insurer_as_written: str | None = None
    insurer_candidates: list[str] = Field(default_factory=list)
    practice: str | None = None
    matched_practices: list[str] = Field(default_factory=list)
    coverage_verdict: CoverageVerdict | None = None
    particular_asked: bool = False
    particular_price: str | None = None

    sede: str | None = None
    sede_names: list[str] = Field(default_factory=list)
    weekday: str | None = None
    hours: list[HoursFact] = Field(default_factory=list)

    slot: str | None = None
    slot_mode: str | None = None
    slot_invalid: bool = False
    inferred_label: str | None = None

    practices: list[str] = Field(default_factory=list)
    dni_last4: str | None = None
    unread_count: int = 0
    from_order: bool | None = None
    confirm_unclear: bool = False
    sede_updated: bool = False

    protocol_number: str | None = None
    coverage_name: str | None = None
    walk_in: bool = False
    requires_authorization: bool = False
    order_validity_days: int | None = None
    photo_retake: bool = False
    waiting_kind: str | None = None
    handoff_kind: str | None = None
    refuse_kind: str | None = None
    mention: str | None = None
    handoff_from_order: bool = False
    no_order_hint: bool = False

    first_touch: bool = False
    must_not_claim: list[str] = Field(default_factory=list)
    cite_verbatim: list[str] = Field(default_factory=list)

    def as_facts_json(self) -> str:
        """Compact JSON for the compose user turn. Empty collections dropped.

        `particular_price` stays in the packet when they asked for a price, even
        when it is null — that null is the instruction not to invent a number.

        Inherited sheet/hours strings stay off this JSON (a `cite_verbatim: true`
        flag only). Code appends the real blobs after compose; the model must
        not see them or it copies them. Hours rows keep sede names, not windows.
        `first_touch` is omitted unless true — absence means do not greet.
        """
        data = self.model_dump(mode="json")
        has_cite = bool(self.cite_verbatim)
        data["cite_verbatim"] = has_cite
        hours = data.get("hours") or []
        if hours:
            data["hours"] = [
                {"sede_name": row["sede_name"]}
                for row in hours
                if (row.get("sede_name") or "").strip()
            ]
        pruned: dict = {}
        for key, value in data.items():
            if value is None or value is False or value == 0 or value == "" or value == []:
                continue
            pruned[key] = value
        if self.particular_asked:
            pruned["particular_asked"] = True
            pruned["particular_price"] = self.particular_price
        return json.dumps(pruned, ensure_ascii=False, indent=2)
