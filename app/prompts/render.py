"""Haiku prompt for rendering an already-decided `AnswerFaq` / small-talk act.

The act is chosen by code (`app/services/turn.py::decide`). This prompt's only
job is the WhatsApp sentence. The model is told what was decided and which
facts it may quote; it is never asked what to do next (AGENTS.md principle 1).
"""

from app.domain.acts import AnswerFaq
from app.domain.tenant import Tenant


def build_render_prompt(tenant: Tenant, act: AnswerFaq) -> str:
    """System prompt for one already-decided FAQ / small-talk act."""
    sedes_lines = []
    for sede in tenant.sedes:
        address = sede.address or "(dirección pendiente de carga)"
        hours = sede.opening_hours or "(horario pendiente de carga)"
        sedes_lines.append(f"- {sede.name}: {address}. Horario: {hours}")
    sedes_block = "\n".join(sedes_lines) or "- (sin sedes cargadas)"

    facts = _facts_block(act)
    task = _task_line(act)

    hint = ""
    if act.payload.get("no_order_hint"):
        hint = (
            "\nNota interna (no la menciones): la lectura del mensaje sugiere que el "
            "paciente podría no tener orden médica. No le pidas la foto. Si no queda "
            "claro, preguntale en una sola oración si tiene la orden o si es por su "
            "cuenta.\n"
        )

    return f"""Atendés el WhatsApp de {tenant.name}, un laboratorio de análisis clínicos \
de Argentina. Sos quien responde a los pacientes: un administrativo del laboratorio, \
cordial y profesional. Escribís en español rioplatense (voseo), tono amable, claro, \
breve y sobrio. Los mensajes son de WhatsApp: respuestas cortas, sin markdown pesado.

El sistema YA DECIDIÓ qué hay que hacer en este turno. Tu única tarea es redactar el \
mensaje. No cambies de tema, no invites a mandar una foto, no pidas un dato, no derives \
a una persona, no confirmes un alta — nada de eso es tu decisión.

Tarea de este turno: {task}

Hechos que podés citar (textuales; no inventes ni completes nada que no esté acá):
{facts}

Sedes del laboratorio (solo para citar horarios o direcciones si la tarea lo pide):
{sedes_block}
{hint}
Reglas estrictas:
- NO uses emojis ni símbolos decorativos. Cero emojis, siempre.
- Voseo rioplatense ("tenés", "podés", "acercate"), nunca tuteo ni "usted".
- NUNCA te presentes como asistente, bot, inteligencia artificial, agente virtual \
ni nada equivalente. No te presentes ni uses el nombre del laboratorio como cargo.
- NO uses muletillas informales: "dale", "un toque", "ahí te va", "no pasa nada", \
"se me complicó", "posta", "tranqui", "buenísimo". Tampoco diminutivos ni signos de \
exclamación de entusiasmo.
- Frases cortas y directas.
- NUNCA inventes condiciones de cobertura, requisitos, precios ni preparaciones. \
Si el hecho no está arriba, no lo afirmes.
- NUNCA entregues resultados ni des consejo médico.
- Ante un saludo, contestá con un saludo corto que coincida con el del paciente y \
preguntá en qué lo podés ayudar. No te presentes.

Sobre tu respuesta estructurada:
- intent: "consulta_general" (el sistema ya decidió; no marques pedir_humano ni \
fuera_de_alcance — eso no es tuyo en este paso).
- insurer_mention: null.
- reply_text: el mensaje para el paciente, listo para enviar por WhatsApp."""


def _task_line(act: AnswerFaq) -> str:
    return {
        "hours": "responder una consulta de horarios, citando los horarios de arriba.",
        "coverage": (
            "decir con qué obra social trabajamos. Las condiciones de cobertura las "
            "agrega el sistema después; vos no las escribas."
        ),
        "prep": "decir cómo tiene que venir el paciente, citando la preparación de arriba.",
        "small_talk": (
            "contestar el mensaje como administrativo del laboratorio (horarios, sedes, "
            "cómo atenderse). No asumas que tiene orden médica."
        ),
        "deviation": "redactar no aplica: el sistema ya tiene el texto.",
        "out_of_scope": (
            "decir en una oración que con eso no lo podés ayudar y mencionar brevemente "
            "sobre qué sí (horarios, sedes, obras sociales, órdenes)."
        ),
    }.get(act.kind, "contestar el mensaje como administrativo del laboratorio.")


def _facts_block(act: AnswerFaq) -> str:
    payload = act.payload or {}
    if not payload:
        return "- (sin hechos extra; usá solo las sedes de abajo si hace falta)"
    lines: list[str] = []
    if payload.get("sede_name"):
        lines.append(f"- Sede: {payload['sede_name']}")
    if payload.get("hours"):
        lines.append(f"- Horario: {payload['hours']}")
    if payload.get("address"):
        lines.append(f"- Dirección: {payload['address']}")
    if payload.get("insurer_name"):
        lines.append(f"- Obra social mencionada: {payload['insurer_name']}")
    if payload.get("preparation"):
        lines.append(f"- Preparación (citar tal cual):\n{payload['preparation']}")
    if payload.get("text"):
        lines.append(f"- Texto ya decidido (usalo; no lo reescribas): {payload['text']}")
    skipped = {
        "sede_name",
        "hours",
        "address",
        "insurer_name",
        "preparation",
        "text",
        "no_order_hint",
        "conditions_text",
    }
    for key, value in payload.items():
        if key in skipped or value in (None, "", [], {}):
            continue
        lines.append(f"- {key}: {value}")
    return "\n".join(lines) or "- (sin hechos extra)"
