"""Turn acts into the sentence the patient reads.

Phase 4 of the mostrador redesign. High-risk copy is a template (confirmation,
handoff, photo invite, coverage/prep quotes, waiting, slot questions). Haiku
phrases only `AnswerFaq` small talk (`kind="general"`), and even then it
receives the act — never "decide what to do".

Patient-facing strings live here, not in inbound.py.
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
from app.domain.tenant import Tenant as TenantConfig
from app.prompts.render import build_render_prompt
from app.services.handoff import DERIVATION_REPLY
from app.services.security import SECURITY_REPLY

# Rioplatense, sober, the tone of a lab admin on WhatsApp. No emojis.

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
ORDER_CONFIRM_ASK = "¿Confirmás que registre estos estudios?"
ORDER_CONFIRM_INVALID = "Necesito que me confirmes con un sí o un no."
ORDER_ASK_PRACTICES = "¿Qué estudio te querés hacer?"
ORDER_PRACTICES_INVALID = (
    "No me quedó claro el estudio. ¿Me decís el nombre, como figura en el nomenclador?"
)
ORDER_UNMATCHED_PRACTICE = (
    "No encuentro ese estudio en el nomenclador. Te derivo con una persona del "
    "laboratorio para que lo confirme y te contacte."
)
ORDER_CONFIRM_LIST_INTRO = "Según la orden, estos son los estudios:"
ORDER_CONFIRM_LIST_INTRO_CHAT = "Estos son los estudios:"
ORDER_CONFIRM_UNREAD_ONE = "Un renglón no se llegó a leer. Eso se confirma en el mostrador."
ORDER_CONFIRM_UNREAD_MANY = "{n} renglones no se llegaron a leer. Eso se confirma en el mostrador."
ORDER_CONFIRM_SEDE = "Sede: {sede}"
ORDER_CONFIRM_DNI = "DNI: ···{last4}"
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
ORDER_REGISTERED_PREFIX = "Tu orden quedó registrada"
ORDER_PREPARED_PREFIX = "Ya tengo todo listo para tu orden"
ORDER_WRITE_FAILED_REPLY = (
    "No pude registrar la orden en el sistema. Te derivo con una persona del "
    "laboratorio para que te ayude."
)
HOURS_ONE = "Atendemos en {sede} en el horario de {hours}."
HOURS_MISSING = "Todavía no tengo el horario de {sede} cargado. Te lo confirmo en un momento."
HOURS_WEEKDAY_ONE = "El {weekday} atendemos en {sede} {hours}."
HOURS_WEEKDAY_NONE = "El {weekday} no atendemos."
HOURS_WEEKDAY_INTRO = "El {weekday} atendemos en:"
COVERAGE_ACCEPTED = "Sí, atendemos por {name}."
COVERAGE_UNKNOWN = (
    "No me queda clara la cobertura. Si me decís la obra social o prepaga te confirmo "
    "si trabajamos con ella."
)
PREP_UNKNOWN = (
    "Para decirte bien la preparación necesito ver la orden. "
    "Si ya la mandaste, en un momento te confirmo."
)
GENERAL_FALLBACK = (
    "Puedo ayudarte con horarios, sedes, obras sociales y órdenes de análisis. ¿En qué te ayudo?"
)


_HANDOFF_COPY: dict[str, str] = {
    "generic": DERIVATION_REPLY,
    "sin_orden": ORDER_SIN_ORDEN_REPLY,
    "unreadable_photo": ORDER_UNREADABLE_REPLY,
    "pipeline_failure": ORDER_PIPELINE_FAILURE_REPLY,
    "particular": ORDER_PARTICULAR_REPLY,
    "dni_give_up": ORDER_DNI_GIVE_UP,
    "sede_give_up": ORDER_SEDE_GIVE_UP,
    "candidate_unresolved": CANDIDATE_UNRESOLVED_REPLY,
    "gates_failed": ORDER_GATES_FAILED_REPLY,
    "gates_unavailable": ORDER_GATES_UNAVAILABLE_REPLY,
    "correction_give_up": ORDER_CORRECT_GIVE_UP,
    "confirm_declined": ORDER_CONFIRM_DECLINED,
    "write_failed": ORDER_WRITE_FAILED_REPLY,
    "unmatched_practice": ORDER_UNMATCHED_PRACTICE,
}


async def render(
    acts: tuple[DialogueAct, ...] | list[DialogueAct],
    tenant: TenantConfig | None,
    *,
    llm=None,
    history: list[dict] | None = None,
    conversation_id: str | None = None,
) -> str:
    """Join one or more acts into a single WhatsApp message.

    A FAQ answered in the middle of a slot is `AnswerFaq` then `AskSlot`,
    rendered in that order and separated by a blank line — the pending
    question is ours, verbatim, never rephrased.
    """
    chunks: list[str] = []
    for act in acts:
        chunk = await _render_one(
            act, tenant, llm=llm, history=history, conversation_id=conversation_id
        )
        if chunk:
            chunks.append(chunk)
    return "\n\n".join(chunks)


async def _render_one(
    act: DialogueAct,
    tenant: TenantConfig | None,
    *,
    llm,
    history: list[dict] | None,
    conversation_id: str | None,
) -> str:
    if isinstance(act, InvitePhoto):
        return ORDER_RESEND_REPLY if act.retake else ORDER_INVITE_REPLY
    if isinstance(act, AckPhoto):
        return ORDER_ACK_REPLY
    if isinstance(act, Waiting):
        return ORDER_EXTRACTING_REPLY if act.kind == "extracting" else ORDER_WRITE_START_REPLY
    if isinstance(act, Refuse):
        return _refuse(act)
    if isinstance(act, Handoff):
        return _handoff(act)
    if isinstance(act, AskSlot):
        return _ask_slot(act)
    if isinstance(act, ConfirmList):
        return _confirm_list(act)
    if isinstance(act, Closing):
        return _closing(act)
    if isinstance(act, AnswerFaq):
        return await _answer_faq(
            act, tenant, llm=llm, history=history, conversation_id=conversation_id
        )
    return ""


def _refuse(act: Refuse) -> str:
    if act.kind == "injection":
        return SECURITY_REPLY
    if act.kind == "unsupported":
        return UNSUPPORTED_REPLY
    if act.kind == "unprocessable_image":
        return IMAGE_REPLY
    if act.reply_text and act.reply_text.strip():
        return act.reply_text.strip()
    return OUT_OF_SCOPE_REPLY


def _handoff(act: Handoff) -> str:
    if act.kind == "insurer_unknown":
        mention = act.dossier.get("mention")
        if act.dossier.get("from_order") and mention:
            return (
                f"La orden menciona {mention!r}, pero no figura entre las coberturas "
                f"con las que trabajamos. Se lo paso a una persona del laboratorio para "
                f"que lo verifique y te contacte."
            )
        if mention:
            return (
                f"{mention!r} no figura entre las coberturas con las que trabajamos. "
                f"Se lo paso a una persona del laboratorio para que lo verifique y "
                f"te contacte."
            )
        return (
            "No figura entre las coberturas con las que trabajamos. "
            "Se lo paso a una persona del laboratorio para que lo verifique y te contacte."
        )
    return _HANDOFF_COPY.get(act.kind, DERIVATION_REPLY)


def _ask_slot(act: AskSlot) -> str:
    if act.slot == "sede":
        if act.mode == "confirm_inferred" and act.inferred_label:
            return ORDER_SEDE_CONFIRM.format(sede=act.inferred_label)
        sedes = act.sede_names or ""
        if act.invalid:
            return ORDER_SEDE_INVALID.format(sedes=sedes)
        return ORDER_ASK_SEDE.format(sedes=sedes)
    if act.slot == "dni":
        if act.mode == "confirm_inferred" and act.inferred_label:
            return ORDER_DNI_CONFIRM.format(last4=act.inferred_label)
        if act.invalid:
            return ORDER_DNI_INVALID
        return ORDER_ASK_DNI
    if act.slot == "insurer":
        if act.mode == "confirm_inferred" and act.inferred_label:
            return ORDER_INSURER_CONFIRM.format(insurer=act.inferred_label)
        if act.candidates:
            return _candidate_question(act.insurer_as_written or "", act.candidates)
        return ORDER_NO_INSURER_ASK
    if act.slot == "correction":
        return ORDER_CORRECT_INVALID if act.invalid else ORDER_CORRECT_ASK
    if act.slot == "practices":
        return ORDER_PRACTICES_INVALID if act.invalid else ORDER_ASK_PRACTICES
    return ""


def _candidate_question(insurer_as_written: str, candidates: tuple[str, ...]) -> str:
    if insurer_as_written:
        lines = [
            f"No me quedó claro cuál es tu obra social en la orden "
            f"(dice {insurer_as_written!r}). ¿Cuál es?"
        ]
    else:
        lines = ["No me quedó claro cuál es tu obra social. ¿Cuál es?"]
    lines += [f"• {name}" for name in candidates]
    lines.append("Respondeme con el nombre tal como figura en tu credencial.")
    return "\n".join(lines)


def _confirm_list(act: ConfirmList) -> str:
    """Practices + sede + partial DNI. Never name, stamp, or diagnosis
    (ADR 0025 as amended by ADR 0033)."""
    blocks: list[str] = []
    if act.note:
        blocks.append(act.note)
    if act.unclear:
        blocks.append(ORDER_CONFIRM_INVALID)
    if act.practices:
        intro = ORDER_CONFIRM_LIST_INTRO if act.from_order else ORDER_CONFIRM_LIST_INTRO_CHAT
        listed = intro + "\n" + "\n".join(f"• {name}" for name in act.practices)
        blocks.append(listed)
    if act.unread_count == 1:
        blocks.append(ORDER_CONFIRM_UNREAD_ONE)
    elif act.unread_count > 1:
        blocks.append(ORDER_CONFIRM_UNREAD_MANY.format(n=act.unread_count))
    extras: list[str] = []
    if act.sede:
        extras.append(ORDER_CONFIRM_SEDE.format(sede=act.sede))
    if act.dni_last4:
        extras.append(ORDER_CONFIRM_DNI.format(last4=act.dni_last4))
    if extras:
        blocks.append("\n".join(extras))
    blocks.append(ORDER_CONFIRM_ASK)
    return "\n\n".join(blocks)


def _closing(act: Closing) -> str:
    if act.protocol_number:
        lines = [
            f"{ORDER_REGISTERED_PREFIX} en *{act.sede_name}* con el número *{act.protocol_number}*."
        ]
    else:
        lines = [f"{ORDER_PREPARED_PREFIX} en *{act.sede_name}*."]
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


async def _answer_faq(
    act: AnswerFaq,
    tenant: TenantConfig | None,
    *,
    llm,
    history: list[dict] | None,
    conversation_id: str | None,
) -> str:
    if act.kind == "hours":
        return _hours(act.payload)
    if act.kind == "coverage":
        return _coverage_quote(act.payload)
    if act.kind == "prep":
        note = (act.payload or {}).get("note")
        return note if note else PREP_UNKNOWN
    return await _general(act, tenant, llm=llm, history=history, conversation_id=conversation_id)


def _hours(payload: dict) -> str:
    weekday = (payload.get("weekday") or "").strip()
    if weekday:
        return _hours_weekday(weekday, payload)
    if payload.get("sede_name"):
        hours = payload.get("hours") or ""
        if hours:
            return HOURS_ONE.format(sede=payload["sede_name"], hours=hours)
        return HOURS_MISSING.format(sede=payload["sede_name"])
    rows = payload.get("sedes") or []
    if not rows:
        return GENERAL_FALLBACK
    lines = ["Horarios:"]
    for row in rows:
        hours = row.get("hours") or "(horario pendiente de carga)"
        lines.append(f"- {row.get('sede_name')}: {hours}")
    return "\n".join(lines)


def _hours_weekday(weekday: str, payload: dict) -> str:
    """Weekday-filtered hours: only sedes open that day, inherited windows."""
    rows = payload.get("sedes") or []
    if not rows:
        return HOURS_WEEKDAY_NONE.format(weekday=weekday)
    if len(rows) == 1:
        row = rows[0]
        hours = (row.get("hours") or "").strip()
        sede = row.get("sede_name") or ""
        if hours:
            return HOURS_WEEKDAY_ONE.format(weekday=weekday, sede=sede, hours=hours)
        return HOURS_MISSING.format(sede=sede)
    lines = [HOURS_WEEKDAY_INTRO.format(weekday=weekday)]
    for row in rows:
        hours = row.get("hours") or "(horario pendiente de carga)"
        lines.append(f"- {row.get('sede_name')}: {hours}")
    return "\n".join(lines)


def _coverage_quote(payload: dict) -> str:
    if payload.get("scope") == "practice":
        return _coverage_practice_quote(payload)
    name = payload.get("name")
    if not name:
        return COVERAGE_UNKNOWN
    return COVERAGE_ACCEPTED.format(name=name)


def _coverage_practice_quote(payload: dict) -> str:
    name = payload.get("name") or ""
    practice = payload.get("practice") or ""
    verdict = payload.get("verdict")
    if verdict == "covered":
        return f"Sí, {name} cubre el estudio de {practice}."
    if verdict == "conditioned":
        excerpt = (payload.get("excerpt") or "").strip()
        lead = f"{name} lo tiene condicionado:"
        if excerpt:
            return f"{lead}\n{excerpt}"
        return lead
    return COVERAGE_UNKNOWN


async def _general(
    act: AnswerFaq,
    tenant: TenantConfig | None,
    *,
    llm,
    history: list[dict] | None,
    conversation_id: str | None,
) -> str:
    """Haiku phrases small talk. The act is the instruction; the patient
    text in `payload` is only there so a greeting can match theirs."""
    if llm is None or tenant is None:
        return GENERAL_FALLBACK
    payload = dict(act.payload or {})
    patient_text = payload.pop("patient_text", "") or ""
    system = build_render_prompt(tenant, "general", payload)
    # The user turn is the act, not "answer the patient". Patient text is
    # quoted as context so a "hola" can be greeted back, nothing more.
    user = (
        "Acto: responder la charla (saludo u orientación general). "
        f"El paciente escribió: {patient_text!r}"
    )
    try:
        proposal = await llm.converse(
            system,
            history or [],
            user,
            conversation_id=conversation_id,
            tenant_id=tenant.id,
        )
    except Exception:  # noqa: BLE001 — phrasing must never become a new way to fail
        return GENERAL_FALLBACK
    text = (proposal.reply_text or "").strip()
    return text or GENERAL_FALLBACK
