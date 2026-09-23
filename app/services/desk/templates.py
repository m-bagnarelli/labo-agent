"""Code-owned patient messages: the ones with consequences (ADR 0061).

The photo ack, the confirmation summary, the "registering" line, the closing
and the handoff notice are fixed text. The patient confirms exactly what will
be written, and a registration never reads as an appointment (ADR 0054).
Copy is rioplatense Spanish; inherited sheet strings (hours, preparation) are
appended verbatim by the caller, never rewritten here.
"""

from __future__ import annotations

from app.domain.tenant import Sede
from app.services.opening_hours import present_opening_hours

HANDOFF = (
    "Le paso tu consulta a una persona del laboratorio para que te responda. "
    "Te van a contactar por este medio. Gracias por aguardar."
)

PHOTO_ACK = "Recibí la foto de la orden. La estoy leyendo y te escribo en un momento."

PHOTO_WHILE_READING = "Ya estoy leyendo una orden. Cuando termine te aviso."

PHOTO_RETAKE = (
    "No pude leer bien la orden. ¿Me mandás otra foto, de frente, con buena luz y que se vea "
    "entera?"
)

UNSUPPORTED_MEDIA = (
    "Por ahora puedo leer mensajes de texto y fotos de órdenes médicas. ¿Me lo escribís?"
)

WRITING = "Perfecto, estoy registrando la orden. Te aviso en un momento."

CONFIRM_QUESTION = "¿Confirmás el alta?"  # ADR 0058


def greeting(lab_name: str) -> str:
    """First-touch line (ADR 0044). Code prefixes it when the very first
    turn ends in a template, where the model's own text is dropped."""
    return f"Hola, gracias por comunicarte con {lab_name}."


def coverage_label(insurer: str | None, particular: bool) -> str | None:
    """How coverage is named to the patient: the sheet name as written, or
    `particular` in lowercase (ADR 0059)."""
    if particular:
        return "particular"
    name = (insurer or "").strip()
    return name or None


def dni_last4(dni: str | None) -> str | None:
    digits = "".join(c for c in (dni or "") if c.isdigit())
    return digits[-4:] if len(digits) >= 4 else None


def confirmation_summary(
    *,
    practices: list[str],
    unread_count: int,
    sede_name: str,
    coverage: str | None,
    dni: str | None,
) -> str:
    """The summary the patient says yes to. Name, doctor and diagnosis never
    appear (ADR 0025): only what the alta writes and where."""
    lines = ["Antes de registrarla, revisá que esté todo bien:"]
    if practices:
        lines.append(f"• Estudios: {', '.join(practices)}")
    if unread_count:
        rows = "renglón" if unread_count == 1 else "renglones"
        lines.append(
            f"• {unread_count} {rows} de la orden no se pudo leer; lo revisan en el mostrador"
        )
    lines.append(f"• Sede: {sede_name}")
    if coverage:
        lines.append(f"• Cobertura: {coverage}")
    last4 = dni_last4(dni)
    if last4:
        lines.append(f"• DNI terminado en {last4}")
    lines.append("")
    lines.append(CONFIRM_QUESTION)
    return "\n".join(lines)


def _coverage_notes(requires_authorization: bool, validity_days: int | None) -> list[str]:
    notes: list[str] = []
    if requires_authorization:
        notes.append("Esta cobertura requiere autorización previa.")
    if validity_days:
        notes.append(f"La orden tiene una validez de {validity_days} días.")
    return notes


def closing_registered(
    *,
    sede_name: str,
    protocol_number: str | None,
    coverage: str | None,
    requires_authorization: bool = False,
    validity_days: int | None = None,
) -> str:
    """The order is in LabWin. Never «turno» or «cita» (ADR 0054)."""
    parts = [f"Listo, quedó registrada en {sede_name}."]
    if protocol_number:
        parts.append(f"Protocolo {protocol_number}.")
    if coverage:
        parts.append(f"Cobertura {coverage}.")
    parts.extend(_coverage_notes(requires_authorization, validity_days))
    return " ".join(parts)


def closing_walk_in(
    *,
    sede_name: str,
    coverage: str | None,
    requires_authorization: bool = False,
) -> str:
    """No order: nothing is registered, the patient comes to the sede (ADR 0060).
    No order validity: there is no order."""
    parts = [f"Acercate a {sede_name}."]
    if coverage:
        parts.append(f"Cobertura {coverage}.")
    parts.extend(_coverage_notes(requires_authorization, None))
    return " ".join(parts)


def sede_hours_line(sede: Sede, hours: str | None = None) -> str | None:
    """`Sede: hours`, from the curated string (ADR 0055/0056). None if empty."""
    shown = present_opening_hours((hours if hours is not None else sede.opening_hours).strip())
    return f"{sede.name}: {shown}" if shown else None


def sede_card(sede: Sede) -> str:
    """Name, address and hours of one sede, as curated (ADR 0052)."""
    lines = [sede.name]
    if sede.address.strip():
        lines.append(sede.address.strip())
    hours = present_opening_hours(sede.opening_hours.strip())
    if hours:
        lines.append(hours)
    return "\n".join(lines)
