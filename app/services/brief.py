"""Build a ReplyBrief from the acts `decide()` already chose.

No I/O. Spanish does not belong here — only machine ids and inherited strings
that code will append after compose (ADR 0043 / 0044). Does not import `turn.py`.
"""

from __future__ import annotations

from app.domain.acts import (
    AckPhoto,
    AnswerFaq,
    AskSlot,
    Closing,
    ConfirmList,
    DialogueAct,
    Handoff,
    InvitePhoto,
    Refuse,
    Waiting,
)
from app.domain.conversation import ConversationState
from app.domain.reply import HoursFact, ReplyBrief
from app.services.opening_hours import present_opening_hours

_ALWAYS_MUST_NOT = ("invent_studies", "conditions_dump", "recite_order", "cite_verbatim")


def is_first_touch(
    state: ConversationState,
    message_type: str,
    history: list[dict] | None,
) -> bool:
    """True only for the first desk WhatsApp of an INICIO text thread.

    Photo ack, extraction outcome, write outcome, and any later INICIO turn
    (history already has an assistant line) are continuations — no re-greet.
    """
    if state != ConversationState.INICIO:
        return False
    if message_type != "text":
        return False
    return not any(turn.get("role") == "assistant" for turn in history or [])


def build_reply_brief(
    acts: tuple[DialogueAct, ...] | list[DialogueAct],
    *,
    patient_text: str | None,
    particular_asked: bool = False,
    first_touch: bool = False,
) -> ReplyBrief:
    """One packet for the whole turn (FAQ + pending slot is one brief)."""
    jobs = [_act_id(act) for act in acts]
    primary = jobs[0] if jobs else "handoff"
    extra = jobs[1:]
    must_not = list(_ALWAYS_MUST_NOT)
    if not first_touch:
        must_not.append("re_greet")
    brief = ReplyBrief(
        act=primary,
        extra_acts=extra,
        patient_text=patient_text,
        particular_asked=particular_asked,
        particular_price=None,
        first_touch=first_touch,
        must_not_claim=must_not,
    )
    for act in acts:
        brief = _merge_act(brief, act)
    if brief.particular_asked and brief.particular_price is None:
        if "price" not in brief.must_not_claim:
            brief.must_not_claim.append("price")
    if brief.unread_count > 0 and "unread_practice_names" not in brief.must_not_claim:
        brief.must_not_claim.append("unread_practice_names")
    return brief


def _act_id(act: DialogueAct) -> str:
    if isinstance(act, AnswerFaq):
        return {
            "hours": "hours_faq",
            "coverage": "coverage_faq",
            "prep": "prep_faq",
            "general": "general",
        }.get(act.kind, "general")
    if isinstance(act, AskSlot):
        return "ask_slot"
    if isinstance(act, ConfirmList):
        return "confirm_list"
    if isinstance(act, InvitePhoto):
        return "invite_photo"
    if isinstance(act, AckPhoto):
        return "ack_photo"
    if isinstance(act, Waiting):
        return "waiting"
    if isinstance(act, Handoff):
        return "handoff"
    if isinstance(act, Refuse):
        return "refuse"
    if isinstance(act, Closing):
        return "closing"
    return "handoff"


def _merge_act(brief: ReplyBrief, act: DialogueAct) -> ReplyBrief:
    if isinstance(act, AnswerFaq):
        return _merge_faq(brief, act)
    if isinstance(act, AskSlot):
        names = [part.strip() for part in (act.sede_names or "").split(",") if part.strip()]
        cites = list(brief.cite_verbatim)
        sheet = (act.sede_sheet or "").strip()
        if sheet and sheet not in cites:
            cites.append(sheet)
            names = []
        return brief.model_copy(
            update={
                "slot": act.slot,
                "slot_mode": act.mode,
                "slot_invalid": act.invalid,
                "inferred_label": act.inferred_label,
                "insurer_candidates": list(act.candidates),
                "insurer_as_written": act.insurer_as_written,
                "sede_names": names or brief.sede_names,
                "cite_verbatim": cites,
            }
        )
    if isinstance(act, ConfirmList):
        return brief.model_copy(
            update={
                "practices": list(act.practices),
                "sede": act.sede,
                "dni_last4": act.dni_last4,
                "insurer": act.insurer,
                "unread_count": act.unread_count,
                "confirm_unclear": act.unclear,
                "from_order": act.from_order,
                "sede_updated": act.note == "sede_changed",
            }
        )
    if isinstance(act, InvitePhoto):
        return brief.model_copy(update={"photo_retake": act.retake})
    if isinstance(act, Waiting):
        return brief.model_copy(update={"waiting_kind": act.kind})
    if isinstance(act, Handoff):
        mention = act.dossier.get("mention")
        return brief.model_copy(
            update={
                "handoff_kind": act.kind,
                "mention": str(mention) if mention else brief.mention,
                "handoff_from_order": bool(act.dossier.get("from_order")),
            }
        )
    if isinstance(act, Refuse):
        return brief.model_copy(update={"refuse_kind": act.kind})
    if isinstance(act, Closing):
        cites = list(brief.cite_verbatim)
        for blob in (act.conditions_text, act.preparation):
            text = (blob or "").strip()
            if text and text not in cites:
                cites.append(text)
        hours = present_opening_hours((act.opening_hours or "").strip())
        sede = (act.sede_name or "").strip()
        if hours and sede and sede != "(sede pendiente)":
            hours = f"{sede}: {hours}"
        if hours and hours not in cites:
            cites.append(hours)
        return brief.model_copy(
            update={
                "sede": act.sede_name,
                "protocol_number": act.protocol_number,
                "coverage_name": act.coverage_name,
                "walk_in": act.walk_in,
                "requires_authorization": act.requires_authorization,
                "order_validity_days": act.order_validity_days,
                "cite_verbatim": cites,
            }
        )
    return brief


def _merge_faq(brief: ReplyBrief, act: AnswerFaq) -> ReplyBrief:
    payload = dict(act.payload or {})
    if act.kind == "coverage":
        return _merge_coverage(brief, payload)
    if act.kind == "hours":
        return _merge_hours(brief, payload)
    if act.kind == "prep":
        note = (payload.get("note") or "").strip()
        cites = list(brief.cite_verbatim)
        if note and note not in cites:
            cites.append(note)
        return brief.model_copy(update={"cite_verbatim": cites})
    matched = payload.get("matched_practices") or []
    names = [str(n) for n in matched if str(n).strip()]
    return brief.model_copy(
        update={
            "matched_practices": names,
            "no_order_hint": bool(payload.get("no_order_hint")),
            "patient_text": payload.get("patient_text") or brief.patient_text,
        }
    )


def _merge_coverage(brief: ReplyBrief, payload: dict) -> ReplyBrief:
    asked = bool(payload.get("particular_asked")) or brief.particular_asked
    name = (payload.get("name") or "").strip() or None
    practice = (payload.get("practice") or "").strip() or None
    verdict = payload.get("verdict")
    excerpt = (payload.get("excerpt") or "").strip()
    cites = list(brief.cite_verbatim)
    coverage_verdict = brief.coverage_verdict
    if payload.get("scope") == "practice":
        if verdict in ("covered", "conditioned", "unknown"):
            coverage_verdict = verdict
        if verdict == "conditioned" and excerpt and excerpt not in cites:
            cites.append(excerpt)
    elif payload.get("verdict") == "rejected":
        coverage_verdict = "rejected"
        as_written = (payload.get("as_written") or "").strip() or None
        name = name or as_written
    elif name:
        coverage_verdict = "accepted"
    else:
        coverage_verdict = "unknown"
    as_written = (payload.get("as_written") or "").strip() or None
    return brief.model_copy(
        update={
            "insurer": name,
            "insurer_as_written": as_written or brief.insurer_as_written,
            "practice": practice,
            "coverage_verdict": coverage_verdict,
            "particular_asked": asked,
            "cite_verbatim": cites,
        }
    )


def _merge_hours(brief: ReplyBrief, payload: dict) -> ReplyBrief:
    weekday = (payload.get("weekday") or "").strip() or None
    rows: list[HoursFact] = []
    cites = list(brief.cite_verbatim)
    if payload.get("sede_name"):
        hours = present_opening_hours((payload.get("hours") or "").strip())
        name = str(payload["sede_name"])
        rows.append(HoursFact(sede_name=name, hours=hours))
        if hours:
            line = f"{name}: {hours}"
            if line not in cites:
                cites.append(line)
    for raw in payload.get("sedes") or []:
        name = str(raw.get("sede_name") or "").strip()
        hours = present_opening_hours(str(raw.get("hours") or "").strip())
        if not name:
            continue
        rows.append(HoursFact(sede_name=name, hours=hours))
        if hours:
            line = f"{name}: {hours}"
            if line not in cites:
                cites.append(line)
    sede = rows[0].sede_name if len(rows) == 1 else brief.sede
    return brief.model_copy(
        update={
            "weekday": weekday,
            "hours": rows or brief.hours,
            "sede": sede,
            "cite_verbatim": cites,
        }
    )
