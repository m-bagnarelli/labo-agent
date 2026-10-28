"""Code-owned patient messages: the ones with consequences (ADR 0061).

The photo ack, the confirmation summary, the "registering" line, the closing
and the handoff notice are fixed text. The patient confirms exactly what will
be written, and a registration never reads as an appointment (ADR 0054).
Copy is rioplatense Spanish; inherited sheet strings (hours) are
appended verbatim by the caller, never rewritten here.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from app.domain.tenant import Sede
from app.providers.knowledge import CoverageEntry
from app.services.opening_hours import present_opening_hours
from app.services.practice_prices import pesos
from app.services.practice_schedule import Visit, results_text
from app.services.study_names import readable_study
from app.services.study_preparation import Preparation

if TYPE_CHECKING:
    from app.services.desk.home_visit import HomeVisitLines

HANDOFF = (
    "Le paso tu consulta a una persona del laboratorio para que te responda. "
    "Te van a contactar por este medio. Gracias por aguardar."
)

PHOTO_ACK = "Recibí tu orden. La estoy leyendo y te escribo en un momento."

PHOTO_WHILE_READING = "Ya estoy leyendo una orden. Cuando termine te aviso."

PHOTO_RETAKE = (
    "No pude leer bien la orden. ¿Me mandás otra foto, de frente, con buena luz y que se vea "
    "entera?"
)

# An order whose study lines are there but none could be read: handwriting,
# not the photo, so a person reads it instead of asking for another
# (ADR 0070 amendment).
HANDOFF_ORDER_UNREAD = (
    "Recibí tu orden. Los estudios los tiene que leer una persona del laboratorio. "
    "Te van a contactar por este medio para seguir con el pedido. Gracias por aguardar."
)

UNSUPPORTED_MEDIA = (
    "Por ahora puedo leer mensajes de texto y órdenes médicas en foto o PDF. ¿Me lo escribís?"
)

WRITING = "Perfecto, estoy registrando la orden. Te aviso en un momento."
# The same delayed notice for a laboratory without LabWin's API, which skips the
# summary and writes nothing (ADR 0100 amendment, 2026-10-26).
PREPARING = "Estoy terminando de preparar tu pedido. Te aviso en un momento."

CONFIRM_QUESTION = "¿Confirmás el alta?"  # ADR 0058


WELCOME_QUESTION = "¿En qué puedo ayudarte? 😊"


def welcome_intro(lab_name: str, assistant_name: str = "") -> str:
    """First-touch welcome without its closing question (ADR 0072). Code
    sends it as its own bubble before the first reply. A laboratory without
    an assistant name gets its unnamed assistant, with the lab's name."""
    name = assistant_name.strip()
    opening = (
        f"👋 ¡Hola! Soy {name}, el asistente virtual con Inteligencia Artificial del Laboratorio."
        if name
        else f"👋 ¡Hola! Soy el asistente virtual con Inteligencia Artificial del {lab_name}."
    )
    return (
        f"{opening}\n\n"
        "Estoy acá para responder tus consultas de forma rápida y en tiempo real.\n\n"
        "También puedo realizar el *preingreso de tu orden*, para que cuando vengas al "
        "Laboratorio tu atención sea mucho más ágil.\n\n"
        "Si no logro comprenderte o preferís hablar con una persona, decímelo y te comunico "
        "con las chicas de Administración."
    )


def welcome(lab_name: str, assistant_name: str = "") -> str:
    """The whole welcome, for a first message that only greets."""
    return f"{welcome_intro(lab_name, assistant_name)}\n\n{WELCOME_QUESTION}"


def handoff_practices_to_review(names: list[str], *, from_order: bool) -> str:
    """Some studies are not in LabWin's nomenclator, or fit several of its
    practices: a person takes over (and picks the practice, ADR 0073), right
    away instead of after questions that lead nowhere. Studies the patient
    typed are named; an order's are not — a doctor's shorthand listed back
    («eritro, hba1c, ac urico…») reads long and technical, and the operator
    sees the rows in the dossier."""
    after = "Te van a contactar por este medio para seguir con el pedido. Gracias por aguardar."
    if from_order:
        which = "Uno de los estudios lo" if len(names) == 1 else "Algunos estudios los"
        return f"Leí la orden. {which} tiene que revisar una persona del laboratorio. {after}"
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} y {names[-1]}"
    which = "Este estudio lo" if len(names) == 1 else "Estos estudios los"
    return f"{which} tiene que revisar una persona del laboratorio: {listed}. {after}"


def coverage_label(insurer: str | None, particular: bool) -> str | None:
    """How coverage is named to the patient: the sheet name as written, or
    «Particular» (capitalized since 2026-10-06; ADR 0059 had it lowercase)."""
    if particular:
        return "Particular"
    name = (insurer or "").strip()
    return name or None


def dni_dotted(dni: str | None) -> str | None:
    """The whole DNI as Argentines write it (39.339.557): the patient checks
    it against their card before the alta."""
    digits = "".join(c for c in (dni or "") if c.isdigit())
    return f"{int(digits):,}".replace(",", ".") if digits else None


def _go_to(sede: Sede, only_sede: bool) -> str:
    """Where the patient goes: «al laboratorio» when it has one sede, whose
    name the patient never chose (Mariano, 2026-10-28); else «a <sede>»."""
    return "al laboratorio" if only_sede else f"a {sede.name}"


def _sole_sede_lines(sede: Sede, hours_label: str, hours: str | None) -> str:
    """A laboratory with one sede: its address and hours, not the sede's name."""
    return "\n".join(line for line in (_where(sede), hours and f"{hours_label}: {hours}") if line)


def _where(sede: Sede) -> str:
    """«Dirección: …», not «Sede: Sede X, address» (Mariano, 2026-10-26); the
    sede's name only when it has no address to show."""
    address = sede.address.strip()
    return f"Dirección: {address}" if address else f"Sede: {sede.name}"


def home_visit_rows(visit: HomeVisitLines) -> list[str]:
    """A home visit's rows (ADR 0107): where, when and what it costs. Code's
    text; the price only when code has one. An insurer that books the visit
    itself (S11) gets no rows: its text goes with the notes."""
    if visit.insurer_text:
        return []
    rows = [f"Domicilio: {visit.address}"]
    if visit.directions:
        rows.append(f"Indicaciones: {visit.directions}")
    if visit.slot:
        rows.append(f"Visita: {visit.slot}")
    if visit.exempt:
        rows.append("Extracción a domicilio: sin cargo")
    elif visit.amount is not None:
        rows.append(f"Extracción a domicilio: {pesos(visit.amount)}")
    return rows


def _visiting(home_visit: HomeVisitLines | None) -> bool:
    """The laboratory books this visit itself (not its insurer, S11)."""
    return home_visit is not None and not home_visit.insurer_text


def confirmation_summary(
    *,
    practices: list[str],
    sede: Sede,
    coverage: str | None,
    dni: str | None,
    home_visit: HomeVisitLines | None = None,
) -> str:
    """The summary the patient says yes to. Name, doctor and diagnosis never
    appear (ADR 0025): only what the alta writes and where. Unread lines are
    the laboratory's to check, not the patient's (ADR 0070 amendment)."""
    lines = ["Antes de registrarla, revisá que esté todo bien:"]
    if practices:
        lines.append(f"• {studies_row(practices)}")
    if home_visit is not None and home_visit.insurer_text:
        lines.append(f"• Domicilio: {home_visit.insurer_text}")
    elif home_visit is not None:
        lines.extend(f"• {row}" for row in home_visit_rows(home_visit))
    else:
        lines.append(f"• {_where(sede)}")
    if coverage:
        lines.append(f"• Cobertura: {coverage}")
    dotted = dni_dotted(dni)
    if dotted:
        lines.append(f"• DNI: {dotted}")
    lines.append("")
    lines.append(CONFIRM_QUESTION)
    return "\n".join(lines)


def studies_row(practices: list[str]) -> str:
    """«Estudios: Urocultivo», or one per line when there are several, each
    in reading order and sentence case (ADR 0081)."""
    names = [readable_study(p) for p in practices]
    if len(names) == 1:
        return f"Estudios: {names[0]}"
    return "Estudios:" + "".join(f"\n   – {name}" for name in names)


def _coverage_notes(requires_authorization: bool) -> list[str]:
    """Only authorization: the order's validity from the coverage list is not
    said once the order is registered (2026-10-06, Mariano)."""
    if requires_authorization:
        return ["Esta cobertura requiere autorización previa."]
    return []


def insurer_notes(entry: CoverageEntry | None) -> list[str]:
    """What an insurer's patient hears about it, as the laboratory wrote it
    in the panel (ADR 0106): its per-order charges, then its notice."""
    if entry is None:
        return []
    notes: list[str] = []
    if entry.order_charges:
        items = [f"{charge.concept} {pesos(charge.amount)}" for charge in entry.order_charges]
        listed = items[0] if len(items) == 1 else f"{', '.join(items[:-1])} y {items[-1]}"
        notes.append(f"Con {entry.name} se cobra aparte: {listed}.")
    if entry.patient_notice.strip():
        notes.append(entry.patient_notice.strip())
    return notes


def _the_studies(practices: list[str]) -> str:
    """«el estudio» for one, «los estudios» otherwise (2026-10-26)."""
    return "el estudio" if len(practices) == 1 else "los estudios"


PREPARATIONS_HEAD = "Indicaciones del laboratorio:"


def preparations_text(preparations: Sequence[Preparation]) -> str | None:
    """The laboratory's preparation of each study, its title in bold above
    the text, which is quoted as written (ADR 0108, principle 4)."""
    if not preparations:
        return None
    parts = [f"*{p.title}*\n{p.body}" for p in preparations]
    return "\n\n".join([PREPARATIONS_HEAD, *parts])


def _closing(
    head: str,
    rows: list[str],
    sede: Sede,
    notes: list[str],
    visit: Visit | None = None,
    home_visit: HomeVisitLines | None = None,
    preparations: Sequence[Preparation] = (),
) -> str:
    """One closing layout: what was done, the facts as bullets, the coverage
    notes, then the studies' preparation (ADR 0108). Hours and address are the
    curated strings, never rewritten (ADR 0052/0055); the days the studies are
    done only narrow which of the sede's days apply (ADR 0074). A home visit
    shows where and when the extraccionista goes instead of the sede's address
    and hours (ADR 0107)."""
    if home_visit is not None:
        rows = [*rows, *home_visit_rows(home_visit)]
        if home_visit.insurer_text:
            notes = [*notes, home_visit.insurer_text]
        if visit is not None and visit.results_days:
            rows.append(f"Resultados: {results_text(visit.results_days)}")
    else:
        rows = [*rows, _where(sede)]
        hours = present_opening_hours(sede.opening_hours.strip())
        if visit is not None and visit.days:
            rows.append(f"Días y horario: {visit.days}")
        elif hours:
            rows.append(f"Horario: {hours}")
        if visit is not None:
            rows.extend(
                f"Días para {readable_study(name)}: {days}" for name, days in visit.per_study
            )
            if visit.results_days:
                rows.append(f"Resultados: {results_text(visit.results_days)}")
    blocks = [head, "\n".join(f"• {row}" for row in rows)]
    if notes:
        blocks.append(" ".join(notes))
    prepared = preparations_text(preparations)
    if prepared:
        blocks.append(prepared)
    return "\n\n".join(blocks)


def closing_registered(
    *,
    sede: Sede,
    protocol_number: str | None,
    practices: list[str],
    coverage: str | None,
    requires_authorization: bool = False,
    visit: Visit | None = None,
    insurer_notes: Sequence[str] = (),
    home_visit: HomeVisitLines | None = None,
    preparations: Sequence[Preparation] = (),
) -> str:
    """The order is in LabWin. Never «turno» or «cita» (ADR 0054)."""
    rows: list[str] = []
    if protocol_number:
        rows.append(f"Protocolo: *{protocol_number}*")
    if practices:
        rows.append(studies_row(practices))
    if coverage:
        rows.append(f"Cobertura: {coverage}")
    return _closing(
        "Listo, tu orden quedó registrada."
        + (" Te visitamos en tu domicilio." if _visiting(home_visit) else ""),
        rows,
        sede,
        [*_coverage_notes(requires_authorization), *insurer_notes],
        visit,
        home_visit,
        preparations,
    )


def closing_preingreso(
    *,
    sede: Sede,
    practices: list[str],
    coverage: str | None,
    requires_authorization: bool = False,
    visit: Visit | None = None,
    insurer_notes: Sequence[str] = (),
    home_visit: HomeVisitLines | None = None,
    preparations: Sequence[Preparation] = (),
    only_sede: bool = False,
) -> str:
    """Preingreso mode: nothing was written to LabWin (the lab has no API, or
    the write is suppressed), so reception loads it by hand. Never «quedó
    registrada» and no protocol line, since there is no protocol yet (ADR 0100)."""
    rows: list[str] = []
    if practices:
        rows.append(studies_row(practices))
    if coverage:
        rows.append(f"Cobertura: {coverage}")
    head = (
        "Listo, ya tomé todos los datos de tu pedido. En el laboratorio lo terminan de cargar "
        f"y te visitamos en tu domicilio para hacerte {_the_studies(practices)}."
        if _visiting(home_visit)
        else "Listo, ya tomé todos los datos de tu pedido. En el laboratorio lo terminan de cargar."
        if home_visit is not None
        else "Listo, ya tomé todos los datos de tu pedido. Cuando te acerques "
        f"{_go_to(sede, only_sede)}, "
        f"en recepción lo terminan de cargar y te hacen {_the_studies(practices)}."
    )
    return _closing(
        head,
        rows,
        sede,
        [*_coverage_notes(requires_authorization), *insurer_notes],
        visit,
        home_visit,
        preparations,
    )


def closing_walk_in(
    *,
    sede: Sede,
    practices: list[str],
    coverage: str | None,
    requires_authorization: bool = False,
    visit: Visit | None = None,
    insurer_notes: Sequence[str] = (),
    home_visit: HomeVisitLines | None = None,
    only_sede: bool = False,
) -> str:
    """No order: nothing is registered, the patient comes to the sede (ADR
    0060) — or, for a home visit, is visited (ADR 0107)."""
    rows: list[str] = []
    if practices:
        rows.append(studies_row(practices))
    if coverage:
        rows.append(f"Cobertura: {coverage}")
    head = (
        f"Listo, te visitamos en tu domicilio para hacerte {_the_studies(practices)}."
        if _visiting(home_visit)
        else "Listo, ya tomé todos los datos de tu pedido."
        if home_visit is not None
        else f"Acercate {_go_to(sede, only_sede)} para hacerte {_the_studies(practices)}."
    )
    return _closing(
        head,
        rows,
        sede,
        [*_coverage_notes(requires_authorization), *insurer_notes],
        visit,
        home_visit,
    )


def sede_hours_line(sede: Sede, hours: str | None = None, *, only_sede: bool = False) -> str | None:
    """`Sede: hours`, from the curated string (ADR 0055/0056). None if empty.
    A laboratory with one sede gets «Dirección: …» and «Horario: …» instead."""
    shown = present_opening_hours((hours if hours is not None else sede.opening_hours).strip())
    if not shown:
        return None
    return _sole_sede_lines(sede, "Horario", shown) if only_sede else f"{sede.name}: {shown}"


def study_days_line(sede: Sede, visit: Visit, *, only_sede: bool = False) -> str | None:
    """`Sede: days and hours` for the studies asked about (ADR 0074), or None
    when they say nothing beyond the sede's hours. A laboratory with one sede
    gets «Dirección: …» and the days under «Horario» or «Días para <study>»."""
    if visit.days:
        if only_sede:
            return _sole_sede_lines(sede, "Horario", visit.days)
        return f"{sede.name}: {visit.days}"
    if visit.per_study:
        if only_sede:
            per_study = (
                f"Días para {readable_study(name)}: {days}" for name, days in visit.per_study
            )
            return "\n".join([_where(sede), *per_study])
        listed = "; ".join(f"{readable_study(name)}, {days}" for name, days in visit.per_study)
        return f"{sede.name}: {listed}"
    return None


RESULTS_PREFIX = "Los resultados de "


def results_line(practices: list[str], days: int) -> str:
    """When results are ready, from the catalog's turnaround (ADR 0074)."""
    what = readable_study(practices[0]) if len(practices) == 1 else "los estudios"
    return f"{RESULTS_PREFIX}{what} están {results_text(days)}."


PARTICULAR_BONUS = (
    "Por el monto, el laboratorio te puede hacer una bonificación: le paso tu consulta a una "
    "persona para que te atienda. Te van a contactar por este medio."
)


def particular_bonus(rows: list[tuple[str, int]]) -> str:
    """The total, then the bonificación and the hand-off: a total above the
    laboratory's `particular_bonus_from` (the biochemist, 2026-10-24)."""
    return f"{particular_total(rows)}\n\n{PARTICULAR_BONUS}"


PRICE_PREFIX = "Precio particular de "


def particular_total(rows: list[tuple[str, int]]) -> str:
    """The particular price of what was asked, from the laboratory's list:
    one total, no breakdown (ADR 0096 amendment). Code's text and sum; the
    model never writes an amount."""
    if len(rows) == 1:
        name, amount = rows[0]
        return f"{PRICE_PREFIX}{readable_study(name)}: {pesos(amount)}"
    total = sum(amount for _, amount in rows)
    return f"{PRICE_PREFIX}los {len(rows)} estudios: {pesos(total)}"


def not_offered(kinds: list[str]) -> str | None:
    """What the laboratory does not do, named by kind («ecografías») or by
    the practice («PPD»): the biochemist, 2026-10-24."""
    kinds = list(dict.fromkeys(k for k in kinds if k))
    if not kinds:
        return None
    named = kinds[0] if len(kinds) == 1 else f"{', '.join(kinds[:-1])} ni {kinds[-1]}"
    return f"En el laboratorio no hacemos {named}."


def sede_card(sede: Sede, *, only_sede: bool = False) -> str:
    """Name, address and hours of one sede, as curated (ADR 0052). A
    laboratory with one sede gets «Dirección: …» and «Horario: …»."""
    if only_sede:
        return _sole_sede_lines(sede, "Horario", present_opening_hours(sede.opening_hours.strip()))
    lines = [sede.name]
    if sede.address.strip():
        lines.append(sede.address.strip())
    hours = present_opening_hours(sede.opening_hours.strip())
    if hours:
        lines.append(hours)
    return "\n".join(lines)


def home_visit_out_of_reach(locality: str) -> str:
    """Beyond the agenda's last distance band (ADR 0107)."""
    return f"Por ahora no hacemos extracciones a domicilio en {locality.strip()}."


def home_visit_address(text: str) -> str:
    """The address read back for the patient to confirm (ADR 0107)."""
    return f"Dirección: {text}"


def home_visit_price(amount: int | None, exempt: bool, insurer: str | None) -> str | None:
    if exempt:
        return f"Con {insurer} la extracción a domicilio no tiene cargo." if insurer else None
    if amount is None:
        return None
    return f"La extracción a domicilio sale {pesos(amount)}."
