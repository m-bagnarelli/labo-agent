"""Turn the acts `decide()` returned into the WhatsApp sentence.

Templates for anything high-risk or institutional (confirmation, handoff,
photo invite, coverage and preparation quotes, waiting, slot questions).
Haiku writes the wrapping sentence only for `AnswerFaq` prose and small talk,
and it is given the *act* — never "answer the patient and decide what to do".
Coverage conditions and preparation notes are appended by code, verbatim
(AGENTS.md principle 4).

Patient-facing copy is rioplatense Spanish, voseo, the tone of a lab admin
on WhatsApp. Constants live here so inbound.py is no longer the copy file.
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
from app.domain.tenant import Tenant
from app.prompts.render import build_render_prompt
from app.services.handoff import DERIVATION_REPLY
from app.services.security import SECURITY_REPLY

# Patient-facing copy is rioplatense Spanish, in the sober tone of an
# Argentine laboratory admin — natural and professional, no emojis.
IMAGE_REPLY = (
    "Gracias por la imagen, no la pude procesar en este momento. "
    "Si tenés alguna consulta, escribime por acá."
)
UNSUPPORTED_REPLY = (
    "Por el momento solo puedo leer mensajes de texto. Contame por escrito en qué te puedo ayudar."
)
ORDER_ACK_REPLY = "Recibí la foto, gracias. Estoy revisando la orden y en un momento te confirmo."
ORDER_EXTRACTING_REPLY = "Estoy leyendo la orden. En un momento te confirmo."
ORDER_INVITE_REPLY = (
    "Con gusto. Mandame una foto de la orden y te confirmo la cobertura. "
    "Procurá que se vea completa, con buena luz y sin sombras."
)
# No medical order: never ask for a photo they do not have, and do not write
# LabWin off a chat alone yet. A person picks it up with what the patient
# already said (ADR 0030). The sin-orden path that collects the practices and
# writes LabWin on its own is a later phase of the mostrador plan.
ORDER_SIN_ORDEN_REPLY = (
    "Entendido, sin orden médica también te podemos atender. "
    "Te va a contactar una persona del laboratorio para coordinar cómo seguimos."
)
ORDER_RESEND_REPLY = (
    "No llegué a leer bien la orden. ¿Podés mandarla de nuevo, de frente y con buena luz?"
)
ORDER_UNREADABLE_REPLY = (
    "Sigo sin poder leer la orden. Te derivo con una persona del laboratorio para que "
    "te ayude con el alta."
)
ORDER_PIPELINE_FAILURE_REPLY = (
    "No pude procesar la foto. Te derivo con una persona del laboratorio para que te ayude."
)
ORDER_NO_INSURER_ASK = (
    "En la orden no figura la obra social. ¿Tenés obra social o prepaga? "
    "Si te atendés como particular, también lo gestionamos."
)
ORDER_PARTICULAR_REPLY = (
    "Entendido. Te va a contactar una persona del laboratorio para pasarte los valores "
    "y coordinar el alta."
)
ORDER_ASK_DNI = "¿Me pasás tu DNI para verificar tus datos?"
ORDER_DNI_INVALID = "No me quedó claro el DNI. ¿Podés escribirlo solo en números, de 7 u 8 dígitos?"
ORDER_DNI_GIVE_UP = (
    "Sigo sin poder identificar el DNI. Te derivo con una persona del laboratorio "
    "para que te ayude."
)
ORDER_ASK_SEDE = "¿En qué sede te atendés? {sedes}."
# ADR 0032 — what the patient let slip before we asked. Something they said
# outright is used without a word; something we only *inferred* (they asked
# about a sede, they mentioned an obra social in a question) is put to them as
# a yes/no, because asking about the hours in Wilde is not choosing Wilde.
#
# "que me mencionaste" rather than the plan's "como me preguntaste": the fact
# is inferred whenever it turned up somewhere other than an answer, which is
# usually a question of theirs but not always (a raw-text read when the
# interpreter is down lands here too). Mentioning is true in every case; only
# asking is not.
ORDER_SEDE_CONFIRM = "¿Te anoto en {sede}, que me mencionaste?"
ORDER_SEDE_CHANGED = "Listo, te anoto en {sede}."
ORDER_INSURER_CONFIRM = "¿Te anoto con {insurer}, que me mencionaste?"
ORDER_DNI_CONFIRM = "¿Te anoto con el DNI terminado en {last4}?"
ORDER_SEDE_INVALID = "No me quedó clara la sede. {sedes}."
ORDER_SEDE_GIVE_UP = (
    "Sigo sin poder identificar la sede. Te derivo con una persona del "
    "laboratorio para que te ayude."
)
CANDIDATE_UNRESOLVED_REPLY = (
    "No logro identificar cuál es tu cobertura. Se lo paso a una persona del "
    "laboratorio para que lo confirme y te contacte."
)
ORDER_GATES_FAILED_REPLY = (
    "Revisé la orden y encontré algo que necesita verificación antes del alta. "
    "Se lo paso a una persona del laboratorio para que lo revise y te contacte."
)
ORDER_GATES_UNAVAILABLE_REPLY = (
    "No puedo validar la orden en este momento. Te derivo con una persona "
    "del laboratorio para que te ayude."
)
# F3.3 / ADR 0025 — confirmation before the write. The practice list is
# shown; name, stamp and diagnosis stay off the message. Phase 4 adds sede
# and the last four of the DNI (amends ADR 0025).
ORDER_CONFIRM_ASK = "¿Confirmás que registre estos estudios?"
ORDER_CONFIRM_INVALID = "Necesito que me confirmes con un sí o un no."
ORDER_CONFIRM_LIST_INTRO = "Según la orden, estos son los estudios:"
ORDER_CONFIRM_UNREAD_ONE = "Un renglón no se llegó a leer. Eso se confirma en el mostrador."
ORDER_CONFIRM_UNREAD_MANY = "{n} renglones no se llegaron a leer. Eso se confirma en el mostrador."
OUT_OF_SCOPE_REPLY = (
    "Con eso no te puedo ayudar. Sí puedo responderte sobre horarios, sedes, obras "
    "sociales y órdenes de análisis. ¿Te sirve algo de eso?"
)
ORDER_CORRECT_ASK = "Por supuesto. ¿Qué necesitás corregir: la sede o el DNI?"
ORDER_CORRECT_INVALID = "No me quedó claro. ¿Qué necesitás corregir: la sede o el DNI?"
ORDER_CORRECT_GIVE_UP = (
    "No logro identificar qué necesitás corregir. Te derivo con una persona del "
    "laboratorio para que te ayude."
)
ORDER_CONFIRM_DECLINED = (
    "Entendido. Se lo paso a una persona del laboratorio para que te ayude con el alta."
)
ORDER_WRITE_START_REPLY = "Estoy registrando la orden. En un momento te confirmo."
# The order really reached LabWin and came back with a protocol number.
ORDER_REGISTERED_PREFIX = "Tu orden quedó registrada"
# Nothing was written (dry-run, or the F2 read-only closing): say what is true
# — the order is interpreted and the patient can come in — without claiming a
# registration that never happened.
ORDER_PREPARED_PREFIX = "Ya tengo todo listo para tu orden"
ORDER_WRITE_FAILED_REPLY = (
    "No pude registrar la orden en el sistema. Te derivo con una persona del "
    "laboratorio para que te ayude."
)

_HANDOFF_COPY = {
    "sin_orden": ORDER_SIN_ORDEN_REPLY,
    "particular": ORDER_PARTICULAR_REPLY,
    "unreadable": ORDER_UNREADABLE_REPLY,
    "pipeline_failure": ORDER_PIPELINE_FAILURE_REPLY,
    "gates_failed": ORDER_GATES_FAILED_REPLY,
    "gates_unavailable": ORDER_GATES_UNAVAILABLE_REPLY,
    "candidate_unresolved": CANDIDATE_UNRESOLVED_REPLY,
    "dni_give_up": ORDER_DNI_GIVE_UP,
    "sede_give_up": ORDER_SEDE_GIVE_UP,
    "correction_give_up": ORDER_CORRECT_GIVE_UP,
    "confirm_declined": ORDER_CONFIRM_DECLINED,
    "write_failed": ORDER_WRITE_FAILED_REPLY,
}

_REFUSE_COPY = {
    "injection": SECURITY_REPLY,
    "unsupported": UNSUPPORTED_REPLY,
    "image_unprocessed": IMAGE_REPLY,
    "out_of_scope": OUT_OF_SCOPE_REPLY,
}


async def render(
    acts: list[DialogueAct],
    tenant: Tenant | None,
    *,
    llm=None,
    history: list[dict] | None = None,
    user_text: str | None = None,
    conversation_id: str | None = None,
) -> str | None:
    """WhatsApp body for `acts`, or None when the only act is a generic handoff
    (apply() then uses the fixed derivation sentence, same as today)."""
    if not acts:
        return None
    parts: list[str] = []
    for act in acts:
        piece = await _render_one(
            act,
            tenant,
            llm=llm,
            history=history,
            user_text=user_text,
            conversation_id=conversation_id,
        )
        if piece:
            parts.append(piece)
    if not parts:
        return None
    return "\n\n".join(parts)


async def _render_one(
    act: DialogueAct,
    tenant: Tenant | None,
    *,
    llm,
    history: list[dict] | None,
    user_text: str | None,
    conversation_id: str | None,
) -> str | None:
    if isinstance(act, InvitePhoto):
        return ORDER_INVITE_REPLY
    if isinstance(act, AckPhoto):
        return ORDER_ACK_REPLY
    if isinstance(act, Waiting):
        return ORDER_EXTRACTING_REPLY if act.kind == "extracting" else ORDER_WRITE_START_REPLY
    if isinstance(act, Refuse):
        return _REFUSE_COPY[act.kind]
    if isinstance(act, Handoff):
        return _render_handoff(act)
    if isinstance(act, AskSlot):
        return _render_ask_slot(act)
    if isinstance(act, ConfirmList):
        return _render_confirm_list(act)
    if isinstance(act, Closing):
        return _render_closing(act)
    if isinstance(act, AnswerFaq):
        return await _render_faq(
            act,
            tenant,
            llm=llm,
            history=history,
            user_text=user_text,
            conversation_id=conversation_id,
        )
    return None


def _render_handoff(act: Handoff) -> str | None:
    mention = act.mention or ""
    if act.template == "insurer_unknown_order":
        return (
            f"La orden menciona {mention!r}, pero no figura entre las coberturas "
            f"con las que trabajamos. Se lo paso a una persona del laboratorio para "
            f"que lo verifique y te contacte."
        )
    if act.template == "insurer_unknown_chat":
        return (
            f"{mention!r} no figura entre las coberturas con las que trabajamos. "
            f"Se lo paso a una persona del laboratorio para que lo verifique y "
            f"te contacte."
        )
    if act.template is None:
        return DERIVATION_REPLY
    return _HANDOFF_COPY.get(act.template, DERIVATION_REPLY)


def _render_ask_slot(act: AskSlot) -> str:
    if act.slot == "photo":
        return ORDER_RESEND_REPLY
    if act.slot == "correction":
        return ORDER_CORRECT_INVALID if act.retry else ORDER_CORRECT_ASK
    if act.slot == "dni":
        if act.mode == "confirm_inferred":
            return ORDER_DNI_CONFIRM.format(last4=act.dni_last4 or "")
        if act.retry:
            return ORDER_DNI_INVALID
        return ORDER_ASK_DNI
    if act.slot == "sede":
        sedes = act.sede_names or ""
        if act.mode == "confirm_inferred":
            return ORDER_SEDE_CONFIRM.format(sede=act.inferred_label or "")
        if act.retry:
            return ORDER_SEDE_INVALID.format(sedes=sedes)
        return ORDER_ASK_SEDE.format(sedes=sedes)
    if act.slot == "coverage":
        if act.mode == "confirm_inferred":
            return ORDER_INSURER_CONFIRM.format(insurer=act.inferred_label or "")
        if act.candidates:
            return _candidate_question(act.insurer_as_written or "", act.candidates)
        return ORDER_NO_INSURER_ASK
    return ORDER_ASK_DNI


def _candidate_question(insurer_as_written: str, candidates: list[str]) -> str:
    shown = insurer_as_written or "esa cobertura"
    lines = [f"No me quedó claro cuál es tu obra social en la orden (dice {shown!r}). ¿Cuál es?"]
    lines += [f"• {name}" for name in candidates]
    lines.append("Respondeme con el nombre tal como figura en tu credencial.")
    return "\n".join(lines)


def _render_confirm_list(act: ConfirmList) -> str:
    """Practices + sede + DNI last 4. Never name, stamp, diagnosis."""
    blocks: list[str] = []
    if act.note:
        blocks.append(act.note)
    if act.unclear:
        blocks.append(ORDER_CONFIRM_INVALID)
    if act.practices:
        listed = ORDER_CONFIRM_LIST_INTRO + "\n" + "\n".join(f"• {name}" for name in act.practices)
        blocks.append(listed)
    if act.unread_count == 1:
        blocks.append(ORDER_CONFIRM_UNREAD_ONE)
    elif act.unread_count > 1:
        blocks.append(ORDER_CONFIRM_UNREAD_MANY.format(n=act.unread_count))
    identity: list[str] = []
    if act.sede:
        identity.append(f"Sede: {act.sede}")
    if act.dni_last4:
        identity.append(f"DNI: ···{act.dni_last4}")
    if identity:
        blocks.append("\n".join(identity))
    blocks.append(ORDER_CONFIRM_ASK)
    return "\n\n".join(blocks)


def _render_closing(act: Closing) -> str:
    sede_name = act.sede_name or "(sede pendiente)"
    if act.protocol:
        lines = [f"{ORDER_REGISTERED_PREFIX} en *{sede_name}* con el número *{act.protocol}*."]
    else:
        lines = [f"{ORDER_PREPARED_PREFIX} en *{sede_name}*."]
    if act.coverage_name:
        lines.append(f"Te confirmo la cobertura: *{act.coverage_name}*.")
    body = "\n".join(lines)
    if act.conditions_text:
        body += f"\n\n{act.conditions_text}"
    extras = []
    if act.requires_authorization:
        extras.append("Requiere autorización previa.")
    if act.order_validity_days:
        extras.append(f"Vigencia de la orden: {act.order_validity_days} días.")
    if extras:
        body += "\n\n" + "\n".join(extras)
    if act.preparation:
        body += f"\n\n{act.preparation}"
    if act.opening_hours:
        body += (
            f"\n\nTe esperamos en el horario de {act.opening_hours}. "
            "Podés acercarte cuando te resulte cómodo para hacerte los estudios."
        )
    else:
        body += "\n\nPodés acercarte cuando te resulte cómodo para hacerte los estudios."
    return body


async def _render_faq(
    act: AnswerFaq,
    tenant: Tenant | None,
    *,
    llm,
    history: list[dict] | None,
    user_text: str | None,
    conversation_id: str | None,
) -> str:
    if act.kind == "deviation":
        return (act.payload.get("text") or "").strip()
    if act.kind == "out_of_scope":
        return (act.payload.get("text") or "").strip() or OUT_OF_SCOPE_REPLY
    if act.kind == "prep":
        if act.payload.get("preparation"):
            return act.payload["preparation"]
        return await _haiku_prose(
            act,
            tenant,
            llm,
            history,
            user_text,
            conversation_id,
            fallback="Decime el estudio y te paso cómo tenés que venir.",
        )
    if act.kind == "hours":
        templated = _hours_template(act)
        prose = await _haiku_prose(
            act, tenant, llm, history, user_text, conversation_id, fallback=templated
        )
        return prose or templated
    if act.kind == "coverage":
        prose = await _haiku_prose(
            act,
            tenant,
            llm,
            history,
            user_text,
            conversation_id,
            fallback=_coverage_fallback(act),
        )
        conditions = act.payload.get("conditions_text")
        if conditions:
            return f"{prose}\n\n{conditions}"
        return prose
    # small_talk
    return await _haiku_prose(
        act,
        tenant,
        llm,
        history,
        user_text,
        conversation_id,
        fallback=(
            "Puedo ayudarte con horarios, sedes, obras sociales y órdenes de análisis. "
            "¿En qué te ayudo?"
        ),
    )


def _hours_template(act: AnswerFaq) -> str:
    sede = act.payload.get("sede_name")
    hours = act.payload.get("hours")
    if sede and hours:
        return f"Atendemos en {sede} en el horario de {hours}."
    if hours:
        return f"Atendemos en el horario de {hours}."
    return "Decime de qué sede y te paso el horario."


def _coverage_fallback(act: AnswerFaq) -> str:
    name = act.payload.get("insurer_name")
    if name:
        return f"Trabajamos con {name}."
    return "Decime la obra social o prepaga y te confirmo la cobertura."


async def _haiku_prose(
    act: AnswerFaq,
    tenant: Tenant | None,
    llm,
    history: list[dict] | None,
    user_text: str | None,
    conversation_id: str | None,
    *,
    fallback: str,
) -> str:
    if llm is None or tenant is None or not user_text:
        return fallback
    try:
        reply = await llm.converse(
            build_render_prompt(tenant, act),
            history or [],
            user_text,
            conversation_id=conversation_id,
            tenant_id=tenant.id,
        )
    except Exception:  # noqa: BLE001 — a failed sentence must not become a failed turn
        return fallback
    text = (getattr(reply, "reply_text", None) or "").strip()
    return text or fallback
