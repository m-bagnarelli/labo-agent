"""Desk tools: what the model may do in a turn, each checked by code (ADR 0061).

The model converses; these are its hands. Every value goes through the same
deterministic validators the old pipeline used (DNI rules, sede tokens,
insurer exact/prefix, Nomen) before it touches the form. Tools only mutate
the in-memory `DeskTurn`: nothing is sent, enqueued or written to LabWin
here. The engine applies the turn in one transaction afterwards.

Terminal tools (`complete_request`, `confirm_order`, `hand_off`) end the turn
and set its outbound message to a template. A spent attempt budget ends it
too, with the handoff notice — the code derives, not the model.

Options the patient answers with a tap (ADR 0078) are code's too: a coverage
lookup that fits several sheet rows sets `choices`, and `ask` marks the
question the model just wrote (has_order, sede) so the engine adds buttons.

Descriptions and hints are Spanish because the model reads them while
talking to a patient in Spanish; names and codes are English.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal, Protocol

import structlog

from app.domain.form import FactSource, FormStatus, IntakeForm, Practice, RequestKind
from app.domain.order import OrderExtraction
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.providers.georef import GeorefUnavailable
from app.providers.knowledge import CoverageEntry, normalize
from app.services.agendas import locate
from app.services.coverage import chat_insurer
from app.services.coverage_practice import evaluate_practice_coverage
from app.services.desk import choices as options
from app.services.desk import home_visit as visits
from app.services.desk import templates
from app.services.gates import GateTables, alias_key, is_administrative_practice, run_gates
from app.services.labwin_tables import LabwinTables, TablesUnavailable
from app.services.not_offered import outside_the_lab
from app.services.opening_hours import hours_clause_for_day, weekday_from_text
from app.services.order_date import local_date
from app.services.practice_prices import ParticularPrice, prices_key
from app.services.practice_schedule import Visit, timings, visit
from app.services.study_preparation import Preparation, preparations_for
from app.services.validators import (
    Ambiguous,
    PracticeMatches,
    claimed_practice_names,
    match_practices,
    resolve_sede,
    validate_dni,
)

log = structlog.get_logger(__name__)

WEEKDAYS = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
BASE_RECORDABLE = ("insurer", "particular", "sede", "dni", "has_order")
BASE_ASKABLE = ("has_order", "sede")
# A laboratory with an active home-visit agenda (ADR 0107) gets these too.
HOME_RECORDABLE = ("home_visit", "address", "address_confirmed", "slot")
HOME_ASKABLE = ("address_confirmation", "slot")
RECORDABLE = BASE_RECORDABLE + HOME_RECORDABLE
ASKABLE = BASE_ASKABLE + HOME_ASKABLE
# A home visit's slots offered as one list (WhatsApp lists hold 10 rows).
SLOTS_OFFERED = 10


class KnowledgeSource(Protocol):
    async def list_coverage(self) -> list[CoverageEntry]: ...


TerminalKind = Literal["summary", "closing_walk_in", "writing", "handoff"]


@dataclass
class Terminal:
    kind: TerminalKind
    message: str
    reason: str = ""


@dataclass
class DeskTurn:
    """Everything one turn's tools read and change. Outputs are applied by
    the engine in a single transaction."""

    tenant: TenantConfig
    form: IntakeForm
    knowledge: KnowledgeSource | None
    tables: LabwinTables | None
    extraction: OrderExtraction | None
    patient_text: str
    now: datetime
    # Database clock (`messages.created_at`), like `form.summary_sent_at`.
    last_inbound_at: datetime | None = None
    # The form was already READY when this turn began: the summary was
    # committed in an earlier turn.
    ready_at_start: bool = False
    # outputs
    citations: list[str] = field(default_factory=list)
    # «En el laboratorio no hacemos …» (ADR 0103): said when the turn ends in
    # a closing or a hand-off, which replace the model's text.
    not_offered: list[str] = field(default_factory=list)
    terminal: Terminal | None = None
    validated_data: dict | None = None
    enqueue_write: bool = False
    # Options to tap under the reply (ADR 0078): sheet rows to pick from, or
    # the field the model's question asks for.
    choices: options.Choices | None = None
    asked: str | None = None
    # What the patient tapped in this burst, normalized: a picked option is
    # settled, never offered again as a list (ADR 0078).
    tapped: frozenset[str] = frozenset()
    # «Sí, confirmo» taps in this burst: the WhatsApp id of the summary each
    # was tapped on, and the id of the latest summary sent (ADR 0078).
    confirm_taps: tuple[str | None, ...] = ()
    summary_wa_id: str | None = None
    # «Quiero cambiar algo» taps in this burst, the same way: one on the
    # latest summary (or on one we cannot tell) blocks `confirm_order`.
    change_taps: tuple[str | None, ...] = ()
    # Home visits (ADR 0107): the active agenda and Georef; `book_home_visit`
    # asks the engine to book the slot in the closing's transaction.
    home_visit: visits.HomeVisitAgenda | None = None
    georef: Any = None
    book_home_visit: bool = False

    def cite(self, text: str | None) -> None:
        """Inherited text (hours, a coverage excerpt) the engine
        appends verbatim after the model's message."""
        text = (text or "").strip()
        if text and text not in self.citations:
            self.citations.append(text)

    def say_not_offered(self, text: str | None) -> None:
        """What the laboratory does not do, in code's words, for a closing or
        hand-off that replaces the model's message (ADR 0103). Otherwise the
        model says it: cited too, the patient read it twice (golden,
        2026-10-26)."""
        if text and text not in self.not_offered:
            self.not_offered.append(text)

    def end(self, kind: TerminalKind, message: str, reason: str = "") -> None:
        self.terminal = Terminal(kind=kind, message=message, reason=reason)
        if kind == "handoff" and self.form.status is not FormStatus.NONE:
            self.form.status = FormStatus.HUMAN


def _object(properties: dict, required: list[str]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


TOOL_DEFINITIONS: list[dict] = [
    {
        "name": "record_field",
        "description": (
            "Anotá en el pedido un dato que el paciente te dio. field: insurer (obra social o "
            "prepaga, como la escribió), particular ('true' si paga de su bolsillo, 'false' si "
            "va con cobertura), sede (nombre o id de la sede), dni (el número que dio como su "
            "documento), has_order ('true' si tiene orden médica, 'false' si no). El sistema "
            "valida el dato; si no valida, te devuelve el motivo y lo volvés a pedir."
        ),
        "strict": True,
        "input_schema": _object(
            {
                "field": {"type": "string", "enum": list(BASE_RECORDABLE)},
                "value": {"type": "string"},
            },
            ["field", "value"],
        ),
    },
    {
        "name": "record_practices",
        "description": (
            "Anotá los estudios que el paciente nombra cuando NO tiene orden (con orden, "
            "los estudios salen de la foto). Pasá los nombres como los escribió. Una categoría "
            "('análisis de sangre') no es un estudio. Solo los que el nomenclador reconoce "
            "quedan anotados. Reemplaza la lista: si agrega un estudio, pasá también los que "
            "ya están anotados en practices; lo que no pases se borra."
        ),
        "strict": True,
        "input_schema": _object(
            {"names": {"type": "array", "items": {"type": "string"}}},
            ["names"],
        ),
    },
    {
        "name": "lookup_coverage",
        "description": (
            "Consultá si hacemos un estudio (insurer null), si trabajamos con una obra social "
            "o prepaga, o las dos cosas: qué dice la planilla para ese estudio con esa "
            "cobertura. Si el estudio no figura pero hay uno muy parecido, devuelve "
            "did_you_mean. No anota nada en el pedido."
        ),
        "strict": True,
        "input_schema": _object(
            {
                "insurer": {"type": ["string", "null"]},
                "practice": {"type": ["string", "null"]},
            },
            ["insurer", "practice"],
        ),
    },
    {
        "name": "lookup_price",
        "description": (
            "Consultá el precio particular (sin obra social) de uno o más estudios: pasá los "
            "nombres como los escribió el paciente, o los anotados en practices. El sistema "
            "agrega el precio total al final de tu mensaje: no lo copies ni des montos. Si "
            "alguno no tiene precio, pasa la conversación a una persona. No anota nada en el "
            "pedido."
        ),
        "strict": True,
        "input_schema": _object(
            {"practices": {"type": "array", "items": {"type": "string"}}},
            ["practices"],
        ),
    },
    {
        "name": "lookup_preparation",
        "description": (
            "Consultá cómo prepararse para uno o más estudios (ayuno, indicaciones): pasá los "
            "nombres como los escribió el paciente, o los anotados en practices si pregunta por "
            "todo el pedido. El sistema agrega las indicaciones del laboratorio al final de tu "
            "mensaje: no las copies, no las resumas y no agregues indicaciones propias. Si "
            "alguno no tiene indicaciones, pasa la conversación a una persona. No anota nada "
            "en el pedido."
        ),
        "strict": True,
        "input_schema": _object(
            {"practices": {"type": "array", "items": {"type": "string"}}},
            ["practices"],
        ),
    },
    {
        "name": "opening_hours",
        "description": (
            "Horarios y dirección de una sede, o de todas si sede es null. Si preguntó por un "
            "día, pasalo en weekday. Si preguntó cuándo puede ir a hacerse estudios, pasalos "
            "en practices (o null): el sistema agrega qué días se hacen y cuándo están los "
            "resultados. El sistema agrega el texto de horarios al final de tu mensaje: no lo "
            "copies."
        ),
        "strict": True,
        "input_schema": _object(
            {
                "sede": {"type": ["string", "null"]},
                "weekday": {
                    "anyOf": [{"type": "string", "enum": list(WEEKDAYS)}, {"type": "null"}]
                },
                "practices": {
                    "anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}]
                },
            },
            ["sede", "weekday", "practices"],
        ),
    },
    {
        "name": "ask",
        "description": (
            "Llamala en la misma respuesta en que le preguntás si tiene orden médica "
            "(has_order) o en qué sede se lo va a hacer (sede): el sistema le agrega botones "
            "para que conteste con un toque. Escribí la pregunta igual, sin enumerar las "
            "opciones. Termina el turno."
        ),
        "strict": True,
        "input_schema": _object(
            {"field": {"type": "string", "enum": list(BASE_ASKABLE)}}, ["field"]
        ),
    },
    {
        "name": "complete_request",
        "description": (
            "Llamala cuando missing esté vacío. Con orden, le muestra al paciente el resumen "
            "para confirmar el alta. Sin orden, cierra diciéndole a qué sede acercarse. "
            "Termina el turno: el mensaje lo pone el sistema."
        ),
        "strict": True,
        "input_schema": _object({}, []),
    },
    {
        "name": "confirm_order",
        "description": (
            "Llamala solo cuando el paciente responde que sí al resumen que le mostraste en "
            "un mensaje anterior. Registra la orden. Termina el turno."
        ),
        "strict": True,
        "input_schema": _object({}, []),
    },
    {
        "name": "hand_off",
        "description": (
            "Pasale la conversación a una persona del laboratorio: si pide hablar con alguien, "
            "si está molesto, o si no podés resolver lo que necesita. Termina el turno."
        ),
        "strict": True,
        "input_schema": _object({"reason": {"type": "string"}}, ["reason"]),
    },
]

TERMINAL_TOOLS = frozenset({"complete_request", "confirm_order", "hand_off"})

_HOME_RECORD = (
    " Para un domicilio también: home_visit ('true' si pide la extracción en su domicilio, "
    "'false' si prefiere ir a una sede), address (la dirección que eligió de la lista), "
    "address_confirmed ('true' si confirma la dirección que le mostraste, 'false' si no), slot "
    "(el turno que eligió, como figura en la lista)."
)
_HOME_ASK = (
    " Para un domicilio también: si la dirección es correcta (address_confirmation) o qué turno "
    "prefiere para la visita (slot); el sistema agrega los botones o la lista de turnos."
)
_LOCATE_ADDRESS: dict = {
    "name": "locate_address",
    "description": (
        "Ubicá la dirección de un domicilio: street es la calle y el número, locality la "
        "localidad o el partido (ej. Bernal, Quilmes, Avellaneda, CABA), floor_apartment el "
        "piso y depto, directions las indicaciones (entre calles, timbre); vacíos si no los "
        "dio. El sistema la anota y agrega la dirección al final de tu mensaje para que la "
        "confirme, o te devuelve varias para que elija de una lista."
    ),
    "strict": True,
    "input_schema": _object(
        {
            "street": {"type": "string"},
            "locality": {"type": "string"},
            "floor_apartment": {"type": "string"},
            "directions": {"type": "string"},
        },
        ["street", "locality", "floor_apartment", "directions"],
    ),
}


def tool_definitions(*, home_visits: bool) -> list[dict]:
    """The tools a turn offers. Without an active home-visit agenda they are
    exactly `TOOL_DEFINITIONS` (the laboratory sees no change, ADR 0107)."""
    if not home_visits:
        return TOOL_DEFINITIONS
    tools = []
    for tool in TOOL_DEFINITIONS:
        if tool["name"] == "record_field":
            tool = _extended(tool, _HOME_RECORD, RECORDABLE)
        elif tool["name"] == "ask":
            tools.append(_LOCATE_ADDRESS)
            tool = _extended(tool, _HOME_ASK, ASKABLE)
        tools.append(tool)
    return tools


def _extended(tool: dict, more: str, fields: tuple[str, ...]) -> dict:
    schema = json.loads(json.dumps(tool["input_schema"]))
    schema["properties"]["field"]["enum"] = list(fields)
    return {**tool, "description": tool["description"] + more, "input_schema": schema}


OFFERED_INSURERS_HINT = (
    "Puede ser más de una de la planilla. La lista para elegir va pegada a tu mensaje, en "
    "este mismo turno: cerrá con una pregunta corta sobre la lista, sin nombrarlas, como "
    "«¿Cuál de estas es la tuya?». No le digas que se la vas a mostrar ni le pidas que te "
    "diga cuál antes de verla. Si elige «Ninguna de estas», decile que no trabajamos con esa "
    "cobertura y ofrecele atenderse como particular."
)
INSURER_NOT_FOUND_HINT = (
    "No figura en la planilla, y la planilla tiene todas las obras sociales y prepagas con "
    "las que trabajamos. Decile directamente que no trabajamos con ella, nombrándola como la "
    "escribió, y ofrecele atenderse como particular. No le pidas cómo figura en la credencial "
    "ni otro nombre."
)


class DeskTools:
    """Dispatch one tool call. Returns `(result, is_error)`; never raises."""

    def __init__(self, turn: DeskTurn):
        self.turn = turn
        self._handlers = {
            "record_field": self._record_field,
            "record_practices": self._record_practices,
            "lookup_coverage": self._lookup_coverage,
            "lookup_price": self._lookup_price,
            "lookup_preparation": self._lookup_preparation,
            "opening_hours": self._opening_hours,
            "locate_address": self._locate_address,
            "ask": self._ask,
            "complete_request": self._complete_request,
            "confirm_order": self._confirm_order,
            "hand_off": self._hand_off,
        }

    async def run(self, name: str, tool_input: dict[str, Any]) -> tuple[dict, bool]:
        if self.turn.terminal is not None:
            return {"ok": False, "error": "turn_closed"}, True
        handler = self._handlers.get(name)
        if handler is None:
            return {"ok": False, "error": "unknown_tool"}, True
        try:
            return await handler(**tool_input)
        except Exception as exc:  # a tool bug is an error result, not a crash
            log.exception("desk.tool_failed", tool=name)
            return {"ok": False, "error": "internal", "detail": type(exc).__name__}, True

    # -- helpers ---------------------------------------------------------------

    @property
    def form(self) -> IntakeForm:
        return self.turn.form

    def _ok(self, **extra) -> tuple[dict, bool]:
        self._sync_insurer_scheduling()
        return {"ok": True, **extra, "missing": self.form.missing()}, False

    def _sync_insurer_scheduling(self) -> None:
        """S11: a home visit whose insurer books it itself asks no address
        nor slot; its text is cited once, when it applies."""
        agenda = self.turn.home_visit
        form = self.form
        text = visits.scheduling_text(form, agenda.settings) if agenda else None
        key = visits.insurer_key(form) if text else None
        if key and form.home_visit_by_insurer != key:
            form.home_visit_by_insurer = key
            form.address = None
            form.slot = None
            form.address_candidates = []
            # The insurer books the visit; the window is still the laboratory's,
            # so the agenda's text stays (Mariano, 2026-10-28).
            self.turn.cite(text)
        elif not key and form.home_visit_by_insurer:
            form.home_visit_by_insurer = None

    def _fail(
        self, field: str | None, error: str, hint: str, *, count: bool = True, **extra
    ) -> tuple[dict, bool]:
        """A value that did not validate. Counted fields hand off when the
        budget is spent."""
        if count and field is not None:
            used = self.form.note_failure(field)
            if self.form.budget_spent(field):
                self.turn.end(
                    "handoff", templates.HANDOFF, reason=f"{field} not resolved after {used} tries"
                )
                return {"ok": False, "error": error, "handed_off": True}, True
        return {"ok": False, "error": error, "hint": hint, **extra}, True

    async def _coverage(self) -> list[CoverageEntry] | None:
        if self.turn.knowledge is None:
            return None
        try:
            return await self.turn.knowledge.list_coverage()
        except Exception as exc:  # noqa: BLE001 — Sheets down is a fact for the model
            log.warning("desk.coverage_unavailable", error=str(exc))
            return None

    async def _coverage_entry(self) -> CoverageEntry | None:
        name = self.form.value("insurer")
        if not name:
            return None
        entries = await self._coverage() or []
        return next((e for e in entries if e.name == name), None)

    async def _gate_tables(self) -> GateTables | None:
        """LabWin's nomenclator (and the names operators resolved for good),
        or None when it cannot be read."""
        if self.turn.tables is None:
            return None
        try:
            return await self.turn.tables.get(self.turn.tenant.id)
        except TablesUnavailable:
            return None

    async def _match(self, names: list[str]) -> PracticeMatches | None:
        tables = await self._gate_tables()
        if tables is None:
            return None
        # What an operator chose for this request (ADR 0073) holds when the
        # patient re-records the studies, like a study remembered for good.
        return match_practices(names, tables.nomen, {**tables.aliases, **_chosen_keys(self.form)})

    def _nomen_unavailable(self) -> tuple[dict, bool]:
        return self._fail(
            None,
            "nomenclator_unavailable",
            "No puedo verificar estudios ahora. Derivá con hand_off.",
            count=False,
        )

    async def _offered(self, claimed: list[str]) -> tuple[list[str], PracticeMatches | None]:
        """What the laboratory does not do, cited for the patient (ADR 0103),
        and the rest matched against Nomen (None: Nomen unreadable). Not a
        clinical analysis is checked first, by name: «eco» is no ECO there;
        then a practice the catalog marks as not done (PPD), with its
        synonyms. A study only partly not done keeps the rest."""
        kinds: list[str] = []
        rest: list[str] = []
        for name in claimed:
            kind = outside_the_lab(name)
            if kind is None:
                rest.append(name)
            elif kind not in kinds:
                kinds.append(kind)
        matches: PracticeMatches | None = PracticeMatches()
        if rest:
            matches = await self._match(rest)
            tables = await self._gate_tables()
            if matches is not None and tables is not None and tables.not_done:
                matches = _without_not_done(matches, tables.not_done, kinds)
        self.turn.say_not_offered(templates.not_offered(kinds))
        return kinds, matches

    def _sede(self, mention: str | None) -> Sede | Ambiguous | None:
        if not mention:
            return None
        exact = self.turn.tenant.get_sede(mention.strip())
        if exact is not None:
            return exact
        return resolve_sede(mention, list(self.turn.tenant.sedes))

    def _sede_names(self) -> str:
        return ", ".join(sede.name for sede in self.turn.tenant.sedes)

    # -- recording -------------------------------------------------------------

    async def _record_field(self, field: str, value: str) -> tuple[dict, bool]:
        value = (value or "").strip()
        if field == "sede" and self.form.is_home_visit:
            return self._fail(
                None,
                "home_visit_sede",
                "Es un domicilio: la visita y el pedido son de la sede de la agenda. Si prefiere "
                "ir a una sede, anotá primero home_visit 'false'.",
                count=False,
            )
        if field == "sede":
            sede = self._sede(value)
            if isinstance(sede, Sede):
                self.form.record("sede_id", sede.id)
                return self._ok(recorded="sede", sede=sede.name)
            if isinstance(sede, Ambiguous):
                return self._fail(
                    "sede_id", "ambiguous_sede", "Nombró más de una sede; preguntale cuál."
                )
            return self._fail(
                "sede_id",
                "unknown_sede",
                f"No es una de nuestras sedes. Las sedes son: {self._sede_names()}.",
            )
        if field == "dni":
            dni = validate_dni(self.turn.patient_text, candidate=value)
            if dni is None:
                return self._fail(
                    "dni",
                    "invalid_dni",
                    "Tiene que ser el número de documento, 7 u 8 dígitos (no teléfono ni "
                    "credencial). Pedíselo de nuevo.",
                )
            self.form.record("dni", dni)
            return self._ok(recorded="dni")
        if field == "insurer":
            return await self._record_insurer(value)
        if field in ("home_visit", "address", "address_confirmed", "slot"):
            return self._record_home_visit(field, value)
        if field in ("particular", "has_order"):
            flag = normalize(value) in ("true", "si", "yes", "1")
            if field == "has_order" and self.form.order_read:
                return self._ok(recorded="has_order", note="La orden ya se leyó.")
            self.form.record(field, flag)
            return self._ok(recorded=field)
        return {"ok": False, "error": "unknown_field"}, True

    # -- home visits (ADR 0107) ------------------------------------------------

    def _record_home_visit(self, field: str, value: str) -> tuple[dict, bool]:
        agenda = self.turn.home_visit
        form = self.form
        yes = normalize(value) in ("true", "si", "yes", "1", normalize(options.ADDRESS_OK))
        if field == "home_visit":
            if not yes:
                self._drop_home_visit()
                return self._ok(recorded="home_visit")
            if agenda is None:
                return self._fail(
                    None,
                    "no_home_visits",
                    "El laboratorio no tiene configuradas las extracciones a domicilio. "
                    "Derivá con hand_off.",
                    count=False,
                )
            sede_id = agenda.sede_id or (
                self.turn.tenant.sole_sede.id if self.turn.tenant.sole_sede else None
            )
            if not sede_id or self.turn.tenant.get_sede(sede_id) is None:
                self.turn.end("handoff", templates.HANDOFF, reason="home-visit agenda has no sede")
                return {"ok": False, "error": "no_sede", "handed_off": True}, True
            form.record("home_visit", True)
            form.record("sede_id", sede_id)
            self.turn.cite(agenda.patient_text)
            return self._ok(recorded="home_visit", cited=bool(agenda.patient_text.strip()))
        if not form.is_home_visit or agenda is None:
            return self._fail(
                None,
                "not_a_home_visit",
                "Primero anotá home_visit 'true' si pide la extracción a domicilio.",
                count=False,
            )
        if field == "address":
            chosen = _picked_address(form.address_candidates, value)
            if chosen is None:
                return self._fail(
                    "address",
                    "unknown_address",
                    "No es una de las direcciones de la lista. Pedile que elija una, o llamá "
                    "locate_address con la dirección que te dé.",
                )
            # Picking it from the list is confirming it.
            return self._settle_address({**chosen, "confirmed": True})
        if field == "address_confirmed":
            address = form.value("address")
            if address is None:
                return self._fail(None, "no_address", "Primero ubicá la dirección.", count=False)
            if not yes:
                form.address = None
                form.address_candidates = []
                return self._ok(recorded="address_confirmed", hint="Pedile la dirección de nuevo.")
            form.record("address", {**address, "confirmed": True})
            return self._ok(recorded="address_confirmed")
        # slot
        slot = visits.find_slot(agenda.slots, value)
        if slot is None:
            return self._fail(
                "slot",
                "unknown_slot",
                "No es uno de los turnos libres. Llamá ask con slot para mostrarle la lista.",
            )
        form.record("slot", visits.slot_fact(slot))
        self.turn.choices = None
        return self._ok(recorded="slot", slot=visits.slot_label(slot))

    def _drop_home_visit(self) -> None:
        form = self.form
        was = form.is_home_visit
        form.record("home_visit", False)
        form.address = None
        form.slot = None
        form.address_candidates = []
        if was and self.turn.tenant.sole_sede is None:
            # The agenda's sede was code's choice, not the patient's.
            form.sede_id = None

    async def _locate_address(
        self, street: str, locality: str, floor_apartment: str, directions: str
    ) -> tuple[dict, bool]:
        agenda = self.turn.home_visit
        if not self.form.is_home_visit or agenda is None:
            return self._fail(
                None,
                "not_a_home_visit",
                "Primero anotá home_visit 'true' si pide la extracción a domicilio.",
                count=False,
            )
        if self.turn.georef is None:
            self.turn.end("handoff", templates.HANDOFF, reason="georef not configured")
            return {"ok": False, "error": "georef_unavailable", "handed_off": True}, True
        origin = agenda.settings.origin
        near = (origin.lat, origin.lon) if origin else None
        try:
            found = await locate(self.turn.georef, street, locality, near=near)
        except GeorefUnavailable:
            self.turn.end("handoff", templates.HANDOFF, reason="georef unavailable")
            return {"ok": False, "error": "georef_unavailable", "handed_off": True}, True
        if found.area is None:
            return self._fail(
                "address",
                "unknown_locality",
                "No reconozco esa localidad. Pedile la localidad o el partido, por ejemplo "
                "Bernal, Quilmes, Avellaneda o CABA.",
            )
        extra = {"floor_apartment": floor_apartment.strip(), "directions": directions.strip()}
        if len(found.candidates) > 1:
            self.form.address_candidates = [
                {"place": c.model_dump(mode="json"), **extra} for c in found.candidates
            ]
            self.turn.choices = options.addresses([c.normalized for c in found.candidates])
            return self._fail(
                None,
                "several_addresses",
                "Hay más de una calle con ese nombre en esa localidad. La lista va pegada a tu "
                "mensaje: preguntale cuál es la suya, sin nombrarlas.",
                count=False,
                choices_offered=True,
            )
        place = found.candidates[0] if found.candidates else found.area
        return self._settle_address(
            {"place": place.model_dump(mode="json"), **extra, "confirmed": False}
        )

    def _settle_address(self, address: dict) -> tuple[dict, bool]:
        """Record the address, then say what code knows: out of reach, no
        price to quote (hand off), or the address to confirm and its price."""
        agenda = self.turn.home_visit
        form = self.form
        form.address_candidates = []
        form.record("address", address)
        priced = visits.visit_quote(form, agenda.settings)
        if priced is not None and not priced.reached:
            locality = address["place"].get("locality") or ""
            # The agenda's hours would read as an offer next to «no llegamos».
            self.turn.citations = [
                c for c in self.turn.citations if c != agenda.patient_text.strip()
            ]
            self.turn.cite(templates.home_visit_out_of_reach(locality))
            self._drop_home_visit()
            return self._ok(
                reached=False,
                hint="El sistema agrega que no llegamos a esa dirección: no lo digas con tus "
                "palabras. Solo ofrecele acercarse a una sede.",
            )
        if priced is None or (priced.amount is None and not priced.exempt):
            self.turn.end("handoff", templates.HANDOFF, reason="home visit without a price")
            return {"ok": False, "error": "no_price", "handed_off": True}, True
        insurer = None if form.is_particular() else form.value("insurer")
        if form.is_particular() or insurer:
            self.turn.cite(templates.home_visit_price(priced.amount, priced.exempt, insurer))
        if address.get("confirmed"):
            return self._ok(
                recorded="address",
                hint="La eligió de la lista: ya está confirmada, no le preguntes si es correcta. "
                "Seguí con lo que falta.",
            )
        self.turn.cite(templates.home_visit_address(visits.address_text(form)))
        return self._ok(
            recorded="address",
            hint="El sistema agrega la dirección: preguntale si es correcta y llamá ask con "
            "address_confirmation.",
        )

    async def _record_insurer(self, mention: str) -> tuple[dict, bool]:
        entries = await self._coverage()
        if entries is None:
            return self._fail(
                None,
                "coverage_unavailable",
                "No puedo consultar la planilla de coberturas ahora. Derivá con hand_off.",
                count=False,
            )
        verdict = self._chat_insurer(entries, mention)
        if verdict.kind == "settled":
            self.turn.choices = None  # settled: a list offered earlier is moot
            self.form.record("insurer", verdict.entries[0].name)
            return self._ok(recorded="insurer", insurer=verdict.entries[0].name)
        if verdict.kind == "list":
            return self._fail(
                "insurer", "several_insurers", OFFERED_INSURERS_HINT, choices_offered=True
            )
        if verdict.kind == "too_many":
            return self._fail(
                "insurer",
                "ambiguous_insurer",
                "Hay muchas coberturas con ese nombre. Pedile que la precise (nombre y "
                "plan, como figura en la credencial).",
            )
        # ADR 0051: an unknown insurer is not a failed attempt.
        return self._fail(None, "insurer_not_found", INSURER_NOT_FOUND_HINT, count=False)

    def _chat_insurer(self, entries: list[CoverageEntry], mention: str):
        """The chat's verdict on an insurer (ADR 0078); a list goes under the
        reply. A name the patient tapped settles."""
        verdict = chat_insurer(entries, mention, tapped=normalize(mention) in self.turn.tapped)
        if verdict.kind == "list":
            self.turn.choices = options.insurers(list(verdict.entries))
        return verdict

    async def _record_practices(self, names: list[str]) -> tuple[dict, bool]:
        if self.form.order_read:
            return self._fail(
                None,
                "order_is_authoritative",
                "Los estudios salen de la orden. Si quiere cambiarlos, derivá con hand_off.",
                count=False,
            )
        claimed = claimed_practice_names(names)
        if not claimed:
            return self._fail(
                "practices",
                "not_a_study",
                "Eso no es el nombre de un estudio. Preguntale qué estudio se quiere hacer.",
            )
        kinds, matches = await self._offered(claimed)
        if matches is None:
            return self._nomen_unavailable()
        if kinds and not matches.matched and not matches.unmatched:
            return self._fail(
                None,
                "not_offered",
                NOT_OFFERED_HINT + " Preguntale si se quiere hacer algún análisis.",
                count=False,
                not_offered=kinds,
            )
        result, is_error = self._record_matches(matches)
        if kinds:
            result["not_offered"] = kinds
            result["not_offered_hint"] = NOT_OFFERED_HINT
        return result, is_error

    def _record_matches(self, matches: PracticeMatches) -> tuple[dict, bool]:
        if matches.ambiguous:
            return self._several_practices(matches)
        if matches.unmatched:
            # ADR 0068: a typo one edit from a single study is a question for
            # the patient, not a failed attempt. `record` replaces the list, so
            # the retry must carry every study.
            did_you_mean = dict(matches.suggestions)
            recognized = [m.name or m.as_written for m in matches.matched]
            if all(name in did_you_mean for name in matches.unmatched):
                return self._fail(
                    None,
                    "did_you_mean",
                    "No lo encontré tal cual. Preguntale si se refiere al estudio de "
                    "did_you_mean. Si dice que sí, volvé a llamar record_practices con todos "
                    "los estudios, usando ese nombre.",
                    count=False,
                    did_you_mean=did_you_mean,
                    recognized=recognized,
                )
            return self._fail(
                "practices",
                "unknown_practices",
                "No figuran en el nomenclador: no digas que los hacemos. Preguntale cómo "
                "figura el estudio. Al volver a llamar record_practices, pasá todos los "
                "estudios.",
                unknown=list(matches.unmatched),
                did_you_mean=did_you_mean,
                recognized=recognized,
            )
        practices = [
            Practice(
                as_written=m.as_written, abbreviation=m.abbreviation, code=m.codigo, name=m.name
            ).model_dump()
            for m in matches.matched
        ]
        self.form.record("practices", practices, FactSource.STATED)
        return self._ok(
            recorded="practices", practices=[p["name"] or p["as_written"] for p in practices]
        )

    def _several_practices(self, matches: PracticeMatches) -> tuple[dict, bool]:
        """A study several Nomen practices fit: an operator picks (ADR 0073).
        Every study named goes on the form — the ones still to choose with
        their candidates — and the turn ends with the code's notice; the
        patient is never asked to tell LabWin's variants apart."""
        candidates = dict(matches.ambiguous)
        practices = [
            Practice(
                as_written=m.as_written, abbreviation=m.abbreviation, code=m.codigo, name=m.name
            ).model_dump()
            for m in matches.matched
        ]
        practices.extend(
            Practice(as_written=name, candidates=list(candidates.get(name, ()))).model_dump()
            for name in matches.unmatched
        )
        self.form.record("practices", practices, FactSource.STATED)
        to_choose = list(matches.unmatched)
        self.turn.end(
            "handoff",
            templates.handoff_practices_to_review(to_choose, from_order=False),
            reason="practices fit several Nomen rows",
        )
        return {"ok": False, "error": "several_variants", "handed_off": True}, True

    # -- lookups ---------------------------------------------------------------

    async def _lookup_coverage(
        self, insurer: str | None, practice: str | None
    ) -> tuple[dict, bool]:
        insurer = (insurer or "").strip()
        practice = (practice or "").strip() or None
        if not insurer:
            if practice is None:
                return {
                    "ok": False,
                    "error": "nothing_to_look_up",
                    "hint": "Pasá una obra social, un estudio o los dos.",
                }, True
            return await self._lookup_practice(practice)
        entries = await self._coverage()
        if entries is None:
            return self._fail(
                None,
                "coverage_unavailable",
                "No puedo consultar la planilla ahora. Derivá con hand_off.",
                count=False,
            )
        verdict = self._chat_insurer(entries, insurer)
        if verdict.kind != "settled":
            if verdict.kind == "list":
                return {
                    "ok": True,
                    "accepted": None,
                    "choices_offered": True,
                    "hint": OFFERED_INSURERS_HINT,
                }, False
            if verdict.kind == "too_many":
                return {
                    "ok": True,
                    "accepted": None,
                    "ambiguous": True,
                    "hint": "Hay muchas con ese nombre: pedile el nombre y el plan, como "
                    "figura en la credencial.",
                }, False
            return {"ok": True, "accepted": False, "hint": INSURER_NOT_FOUND_HINT}, False
        self.turn.choices = None
        entry = verdict.entries[0]
        result: dict[str, Any] = {
            "ok": True,
            "accepted": True,
            "insurer": entry.name,
            "requires_authorization": entry.requires_authorization,
        }
        notes = templates.insurer_notes(entry)
        for note in notes:
            self.turn.cite(note)
        if notes:
            result["notes_hint"] = INSURER_NOTES_HINT
        if practice:
            result.update(await self._practice_verdict(entry, practice))
        return result, False

    async def _lookup_practice(self, practice: str) -> tuple[dict, bool]:
        """Whether we do a study, before there is an insurer or a request
        (ADR 0068). Reads Nomen only; records nothing."""
        claimed = claimed_practice_names([practice])
        if not claimed:
            return {
                "ok": False,
                "error": "not_a_study",
                "hint": "Eso no es el nombre de un estudio. Preguntale cuál.",
            }, True
        kinds, matches = await self._offered(claimed)
        if kinds:
            return {"ok": True, **_not_offered_result(kinds)}, False
        if matches is None:
            return self._nomen_unavailable()
        return {"ok": True, **_practice_known(matches)}, False

    async def _practice_verdict(self, entry: CoverageEntry, practice: str) -> dict:
        kinds, matches = await self._offered(claimed_practice_names([practice]))
        if kinds:
            return _not_offered_result(kinds)
        if matches is None:
            return {"practice_verdict": "unknown"}
        if not matches.matched:
            return _practice_known(matches)
        verdict = evaluate_practice_coverage(entry, matches.matched[0])
        if verdict.excerpt:
            self.turn.cite(verdict.excerpt)
        return {**_practice_known(matches), "practice_verdict": verdict.verdict.value}

    async def _lookup_price(self, practices: list[str]) -> tuple[dict, bool]:
        """The particular price of the studies named, as one total (ADR 0096
        amendment). A study is priced only when the practices it resolves to
        are exactly a priced set; the total is code's sum, cited, never the
        model's. One without a price hands off. Records nothing."""
        claimed = claimed_practice_names(practices or [])
        if not claimed:
            return {
                "ok": False,
                "error": "not_a_study",
                "hint": "Eso no es el nombre de un estudio. Preguntale cuál.",
            }, True
        kinds, matches = await self._offered(claimed)
        if kinds and matches is not None and not matches.matched and not matches.unmatched:
            return {"ok": True, **_not_offered_result(kinds)}, False
        result, is_error = await self._price(matches)
        if kinds:
            result.update(_not_offered_result(kinds))
        return result, is_error

    async def _price(self, matches: PracticeMatches | None) -> tuple[dict, bool]:
        tables = await self._gate_tables()
        if matches is None or tables is None:
            self.turn.end("handoff", templates.HANDOFF, reason="prices unavailable")
            return {"ok": False, "error": "prices_unavailable", "handed_off": True}, True
        studies: dict[str, list] = {}
        for m in matches.matched:
            studies.setdefault(m.as_written, []).append(m)
        priced: list[tuple[str, int]] = []
        without_price: list[str] = []
        quoted: set[str] = set()
        for written, parts in studies.items():
            key = prices_key(p.abbreviation for p in parts if p.abbreviation)
            price = tables.prices.get(key)
            if price is not None:
                # «TSH» and «tirotrofina» are one study, quoted once.
                if key not in quoted:
                    quoted.add(key)
                    # As the laboratory's list names it: «TSH», not Nomen's index name.
                    priced.append((price.written, price.amount))
            else:
                # A study that is several practices goes by its own name (ADR 0081).
                without_price.append(parts[0].name or written if len(parts) == 1 else written)
        several = [name for name, _ in matches.ambiguous]
        without_price.extend(several)
        unknown = [name for name in matches.unmatched if name not in several]
        if unknown:
            # No partial total: the study is named first, then priced.
            return {
                "ok": True,
                "cited": False,
                "unknown": unknown,
                "did_you_mean": dict(matches.suggestions),
                "unknown_hint": "Los de unknown no figuran en el nomenclador: no digas que los "
                "hacemos. Preguntale cómo figura el estudio; todavía no hay precio.",
            }, False
        if without_price:
            # Never «no tiene precio por acá» (Mariano, 2026-10-23): a person answers.
            self.turn.end(
                "handoff",
                templates.HANDOFF,
                reason="no particular price for " + ", ".join(without_price),
            )
            return {"ok": True, "without_price": without_price, "handed_off": True}, False
        labels = [label for label, _ in priced]
        if self._bonus_hand_off(priced):
            return {"ok": True, "priced": labels, "handed_off": True}, False
        self.turn.cite(templates.particular_total(priced))
        return {"ok": True, "priced": labels, "cited": True}, False

    async def _lookup_preparation(self, practices: list[str]) -> tuple[dict, bool]:
        """How to prepare for the studies named, as the laboratory wrote it
        (ADR 0108 amendment): every study has a text → code cites them, each
        once; one without → a person answers, never «no tengo esa
        información». A study of several practices has one when any of them
        does («Urocultivo»: RDC). Records nothing."""
        claimed = claimed_practice_names(practices or [])
        if not claimed:
            return {
                "ok": False,
                "error": "not_a_study",
                "hint": "Eso no es el nombre de un estudio. Preguntale para cuál.",
            }, True
        kinds, matches = await self._offered(claimed)
        if kinds and matches is not None and not matches.matched and not matches.unmatched:
            return {"ok": True, **_not_offered_result(kinds)}, False
        result, is_error = await self._preparation(matches)
        if kinds:
            result.update(_not_offered_result(kinds))
        return result, is_error

    async def _preparation(self, matches: PracticeMatches | None) -> tuple[dict, bool]:
        tables = await self._gate_tables()
        if matches is None or tables is None:
            self.turn.end("handoff", templates.HANDOFF, reason="preparations unavailable")
            return {"ok": False, "error": "preparations_unavailable", "handed_off": True}, True
        studies: dict[str, list] = {}
        for m in matches.matched:
            studies.setdefault(m.as_written, []).append(m)
        found: list[Preparation] = []
        without: list[str] = []
        for written, parts in studies.items():
            own = preparations_for((p.abbreviation for p in parts), tables.preparations)
            if own:
                found.extend(p for p in own if p not in found)
            else:
                # A study that is several practices goes by its own name (ADR 0081).
                without.append(parts[0].name or written if len(parts) == 1 else written)
        several = [name for name, _ in matches.ambiguous]
        without.extend(several)
        unknown = [name for name in matches.unmatched if name not in several]
        if unknown:
            # The study is named first, then its preparation.
            return {
                "ok": True,
                "cited": False,
                "unknown": unknown,
                "did_you_mean": dict(matches.suggestions),
                "unknown_hint": "Los de unknown no figuran en el nomenclador: no digas que los "
                "hacemos. Preguntale cómo figura el estudio.",
            }, False
        if without:
            self.turn.end(
                "handoff",
                templates.HANDOFF,
                reason="no preparation text for " + ", ".join(without),
            )
            return {"ok": True, "without_preparation": without, "handed_off": True}, False
        self.turn.cite(templates.preparations_text(found))
        return {"ok": True, "prepared": [p.title for p in found], "cited": True}, False

    def _bonus_hand_off(self, priced: list[tuple[str, int]]) -> bool:
        """«Cuando la suma es mayor a $150.000 … derivar a humano» (the
        biochemist): above the laboratory's threshold the total comes with the
        bonificación and a person decides it. True when it handed off."""
        total = sum(amount for _, amount in priced)
        bonus_from = self.turn.tenant.particular_bonus_from
        if bonus_from is None or total <= bonus_from:
            return False
        self.turn.end(
            "handoff",
            templates.particular_bonus(priced),
            reason=f"particular total {total} above bonus threshold {bonus_from}",
        )
        return True

    async def _opening_hours(
        self, sede: str | None, weekday: str | None, practices: list[str] | None = None
    ) -> tuple[dict, bool]:
        # The model does not always pass «hoy» or «mañana» on: the message says it.
        weekday = weekday or weekday_from_text(self.turn.patient_text, self.turn.now)
        if sede:
            found = self._sede(sede)
            if not isinstance(found, Sede):
                return {
                    "ok": False,
                    "error": "unknown_sede",
                    "hint": f"Las sedes son: {self._sede_names()}.",
                }, True
            sedes = [found]
        else:
            sedes = list(self.turn.tenant.sedes)
        studies, extra = await self._studies_for_hours(practices)
        timing = (await self._gate_tables() or GateTables([], [], [])).timing
        only_sede = self.turn.tenant.sole_sede is not None
        open_that_day: list[str] = []
        for candidate in sedes:
            visit_ = practice_visit(candidate, studies, timing) if studies else None
            days_line = (
                templates.study_days_line(candidate, visit_, only_sede=only_sede)
                if visit_
                else None
            )
            if weekday:
                clause = hours_clause_for_day(candidate.opening_hours, weekday)
                if clause is None:
                    continue
                self.turn.cite(
                    days_line or templates.sede_hours_line(candidate, clause, only_sede=only_sede)
                )
            elif days_line:
                self.turn.cite(days_line)
            else:
                self.turn.cite(templates.sede_card(candidate, only_sede=only_sede))
            open_that_day.append(candidate.name)
        if studies and sedes:
            results = practice_visit(sedes[0], studies, timing).results_days
            if results:
                self.turn.cite(templates.results_line([name for name, _ in studies], results))
        return {
            "ok": True,
            "sedes": open_that_day,
            "weekday": weekday,
            "cited": True,
            **extra,
        }, False

    async def _studies_for_hours(
        self, practices: list[str] | None
    ) -> tuple[list[tuple[str, str | None]], dict]:
        """The studies asked about, as (Nomen name, abbreviation), and what to
        tell the model about the rest. Records nothing (ADR 0074)."""
        claimed = claimed_practice_names(practices or [])
        if not claimed:
            return [], {}
        matches = await self._match(claimed)
        if matches is None:
            return [], {"practices_unchecked": True}
        studies = [(m.name or m.as_written, m.abbreviation) for m in matches.matched]
        extra: dict[str, Any] = {"practices": [name for name, _ in studies]}
        if matches.unmatched:
            extra["practices_without_days"] = list(matches.unmatched)
        return studies, extra

    async def _ask(self, field: str) -> tuple[dict, bool]:
        """Mark the question the model wrote, so the engine adds the buttons
        for it (ADR 0078). Only while that field is still to be asked."""
        slot = "sede_id" if field == "sede" else field
        if slot not in self.form.missing():
            return {"ok": False, "error": "not_missing", "hint": "Ese dato ya está."}, True
        self.turn.asked = field
        if field == "address_confirmation":
            self.turn.choices = options.address_confirmation()
        if field == "slot":
            offered = (self.turn.home_visit.slots if self.turn.home_visit else [])[:SLOTS_OFFERED]
            if not offered:
                self.turn.asked = None
                self.turn.end("handoff", templates.HANDOFF, reason="home visit without free slots")
                return {"ok": False, "error": "no_free_slots", "handed_off": True}, True
            self.turn.choices = options.slots(
                [(visits.slot_label(s), visits.slot_title(s)) for s in offered]
            )
            return {"ok": True, "slots": [visits.slot_label(s) for s in offered]}, False
        return {"ok": True}, False

    # -- terminal --------------------------------------------------------------

    async def _complete_request(self) -> tuple[dict, bool]:
        form = self.form
        if form.status in (FormStatus.WRITING, FormStatus.DONE, FormStatus.HUMAN):
            return {"ok": False, "error": f"request_{form.status.value.lower()}"}, True
        missing = form.missing()
        if missing:
            return {"ok": False, "error": "incomplete", "missing": missing}, True
        sede = self.turn.tenant.get_sede(form.value("sede_id"))
        if sede is None:
            return {"ok": False, "error": "unknown_sede"}, True
        home = None
        if form.is_home_visit and form.home_visit_by_insurer and self.turn.home_visit:
            home = visits.lines_for(form, self.turn.home_visit.settings)
        elif form.is_home_visit:
            checked = self._check_home_visit()
            if isinstance(checked, tuple):
                return checked
            home = checked
        entry = await self._coverage_entry()
        coverage = templates.coverage_label(form.value("insurer"), form.is_particular())
        authorization = bool(entry.requires_authorization) if entry else False
        notes = [] if form.is_particular() else templates.insurer_notes(entry)

        if form.kind is RequestKind.WALK_IN:
            tables = await self._gate_tables()
            visit = practice_visit(
                sede, study_practices(None, form), tables.timing if tables else {}
            )
            # The closing carries the sede's hours and the studies' days itself.
            only_sede = self.turn.tenant.sole_sede is not None
            repeated = {templates.sede_hours_line(sede, only_sede=only_sede), *notes}
            repeated.add(templates.study_days_line(sede, visit, only_sede=only_sede))
            self.turn.citations = [
                c
                for c in self.turn.citations
                if c not in repeated and not c.startswith(templates.RESULTS_PREFIX)
            ]
            if form.is_particular() and tables is not None:
                # Particular hears what it costs, asked or not, under the same
                # rules as `lookup_price` (ADR 0096 amendment 2026-10-26): the
                # closing's price replaces one already cited.
                priced = particular_prices(form, tables.prices)
                if priced and self._bonus_hand_off(priced):
                    return {"ok": True, "handed_off": True}, False
                if priced:
                    self.turn.citations = [
                        c for c in self.turn.citations if not c.startswith(templates.PRICE_PREFIX)
                    ]
                    self.turn.citations.append(templates.particular_total(priced))
            prepared = templates.preparations_text(
                preparations_for(
                    (abbreviation for _, abbreviation in study_practices(None, form)),
                    tables.preparations if tables else {},
                )
            )
            if prepared:
                # Last, after the price: the closing's cited texts follow it.
                self.turn.citations.append(prepared)
            if home is not None and home.insurer_text:
                # The closing carries the insurer's text itself (S11).
                self.turn.citations = [c for c in self.turn.citations if c != home.insurer_text]
            form.status = FormStatus.DONE
            # The engine books the slot when it applies the turn (ADR 0107).
            self.turn.book_home_visit = home is not None and not home.insurer_text
            self.turn.end(
                "closing_walk_in",
                templates.closing_walk_in(
                    sede=sede,
                    practices=practice_names(None, form),
                    coverage=coverage,
                    requires_authorization=authorization,
                    visit=visit,
                    insurer_notes=notes,
                    home_visit=home,
                    only_sede=only_sede,
                ),
            )
            return {"ok": True, "closed": "walk_in"}, False

        if self.turn.extraction is None:
            self.turn.end("handoff", templates.HANDOFF, reason="order read but extraction missing")
            return {"ok": False, "error": "order_missing", "handed_off": True}, True
        gated = await self._run_gates(entry)
        if gated is not None:
            return gated
        if not self.turn.tenant.has_labwin_api:
            # Nothing is written and reception checks the order: the patient
            # confirms nothing (ADR 0100 amendment). The write path takes the
            # preingreso branch and sends its closing.
            form.status = FormStatus.WRITING
            self.turn.enqueue_write = True
            self.turn.end("writing", templates.PREPARING)
            return {"ok": True, "preingreso": True}, False
        form.status = FormStatus.READY
        form.confirmation_hash = form.fingerprint()
        # Stamped with the database clock when the turn commits.
        form.summary_sent_at = None
        practices = self._summary_practices()
        self.turn.end(
            "summary",
            templates.confirmation_summary(
                practices=practices,
                sede=sede,
                coverage=coverage,
                dni=form.value("dni"),
                home_visit=home,
            ),
        )
        return {"ok": True, "summary_sent": True}, False

    def _check_home_visit(self) -> visits.HomeVisitLines | tuple[dict, bool]:
        """Before closing a home visit: its slot is still free and code has a
        price for its address (ADR 0107). A slot taken meanwhile is asked
        again; anything else goes to a person."""
        agenda = self.turn.home_visit
        form = self.form
        if agenda is None:
            self.turn.end("handoff", templates.HANDOFF, reason="home-visit agenda gone")
            return {"ok": False, "error": "no_home_visits", "handed_off": True}, True
        chosen = (form.value("slot") or {}).get("starts_at")
        if chosen not in {s.starts_at.isoformat() for s in agenda.slots}:
            form.slot = None
            return {
                "ok": False,
                "error": "slot_taken",
                "hint": "Ese turno ya no está libre. Decíselo y llamá ask con slot para que "
                "elija otro.",
                "missing": form.missing(),
            }, True
        priced = visits.visit_quote(form, agenda.settings)
        if priced is None or not priced.reached or (priced.amount is None and not priced.exempt):
            self.turn.end("handoff", templates.HANDOFF, reason="home visit without a price")
            return {"ok": False, "error": "no_price", "handed_off": True}, True
        return visits.lines_for(form, agenda.settings)

    def _summary_practices(self) -> list[str]:
        return practice_names(self.turn.validated_data, self.form)

    async def _run_gates(self, entry: CoverageEntry | None) -> tuple[dict, bool] | None:
        """Pre-write gates (ADR 0012/0018). None = proceed; a critical finding
        always derives (ADR 0101: nothing relaxes the gates)."""
        try:
            if self.turn.tables is None:
                raise TablesUnavailable("no tables reader")
            tables = await self.turn.tables.get(self.turn.tenant.id)
        except TablesUnavailable as exc:
            self.turn.end("handoff", templates.HANDOFF, reason=f"gates unavailable: {exc}")
            return {"ok": False, "error": "gates_unavailable", "handed_off": True}, True
        particular = self.form.is_particular()
        # What an operator chose for this request beats what is remembered.
        chosen = _chosen_keys(self.form)
        report = run_gates(
            _with_chosen_practices(self.turn.extraction, self.form),
            entry,
            nomen_rows=tables.nomen,
            obrasoc_rows=tables.obrasoc,
            medicos_rows=tables.medicos,
            particular=particular,
            skip_photo_order=particular,
            aliases={k: v for k, v in tables.aliases.items() if k not in chosen},
            context_aliases={k: v for k, v in tables.context_aliases.items() if k not in chosen},
            needs_insurer_code=self.turn.tenant.has_labwin_api,
            not_done=tables.not_done,
            today=local_date(self.turn.now),
        )
        self.turn.validated_data = report.validated_data
        if report.critical:
            self.turn.end("handoff", templates.HANDOFF, reason="gates failed")
            return {"ok": False, "error": "gates_failed", "handed_off": True}, True
        return None

    async def _confirm_order(self) -> tuple[dict, bool]:
        form = self.form
        if not self.turn.ready_at_start or form.status is not FormStatus.READY:
            return {
                "ok": False,
                "error": "no_pending_confirmation",
                "hint": "Primero mostrale el resumen con complete_request.",
            }, True
        answered = (
            form.summary_sent_at is not None
            and self.turn.last_inbound_at is not None
            and self.turn.last_inbound_at > form.summary_sent_at
        )
        if not answered:
            return {
                "ok": False,
                "error": "summary_not_answered",
                "hint": "El paciente todavía no respondió el resumen; esperá su respuesta.",
            }, True
        tapped_on = {wa_id for wa_id in self.turn.confirm_taps if wa_id}
        if tapped_on and self.turn.summary_wa_id and self.turn.summary_wa_id not in tapped_on:
            return {
                "ok": False,
                "error": "old_summary_tapped",
                "hint": "Tocó «Sí, confirmo» en un resumen anterior, no en el último. "
                "Preguntale si confirma el último resumen que le mandaste.",
            }, True
        if form.confirmation_hash != form.fingerprint():
            return {
                "ok": False,
                "error": "form_changed",
                "hint": "Cambió algo desde el resumen. Llamá complete_request para mostrarle "
                "el resumen nuevo.",
            }, True
        latest = self.turn.summary_wa_id
        if any(
            wa_id is None or latest is None or wa_id == latest for wa_id in self.turn.change_taps
        ):
            return {
                "ok": False,
                "error": "change_requested",
                "hint": "Tocó «Quiero cambiar algo» en el resumen: no confirmes el alta. "
                "Preguntale qué quiere cambiar.",
            }, True
        form.status = FormStatus.WRITING
        self.turn.enqueue_write = True
        self.turn.end("writing", templates.WRITING)
        return {"ok": True, "registering": True}, False

    async def _hand_off(self, reason: str) -> tuple[dict, bool]:
        self.turn.end("handoff", templates.HANDOFF, reason=f"model: {reason}")
        return {"ok": True, "handed_off": True}, False


def practice_visit(
    sede: Sede,
    practices: list[tuple[str, str | None]],
    timing: dict[str, tuple[tuple[int, ...], int]],
) -> Visit:
    """When to come to `sede` for these (name, abbreviation) studies and when
    their results are ready, from the laboratory's catalog (ADR 0074)."""
    return visit(sede.opening_hours, timings(practices, timing))


def _with_chosen_practices(extraction: OrderExtraction, form: IntakeForm) -> OrderExtraction:
    """The order with the abbreviation an operator chose for a line it was
    handed off for (ADR 0073): the gates match it exactly instead of finding
    the same several candidates again. A line resolved to several practices
    (ADR 0079) is checked once per practice; a line the operator removed is
    not checked again. The abbreviation vision read is not a choice: the
    order keeps it, and the gates weigh it after a remembered study."""
    chosen: dict[str, list[str]] = {}
    for p in form.practice_list():
        if p.resolved:
            chosen.setdefault(p.as_written, []).append(p.abbreviation)
    removed = {p.as_written for p in form.practice_list(include_removed=True) if p.removed}
    if not chosen and not removed:
        return extraction
    practices = []
    for p in extraction.practices:
        written = (p.name or "").strip()
        if written in removed:
            continue
        practices.extend(
            p.model_copy(update={"abbreviation": abbrev})
            for abbrev in chosen.get(written) or [p.abbreviation]
        )
    return extraction.model_copy(update={"practices": practices})


def _chosen_keys(form: IntakeForm) -> dict[str, tuple[str, ...]]:
    """What an operator chose for this request's studies (ADR 0073), shaped
    like the studies remembered for good: `alias_key` → abbreviations. Only
    resolved lines: an abbreviation vision read must not hide a remembered
    study (staging, 2026-10-24: «HbA1C» hid HbA1c → A1C)."""
    chosen: dict[str, tuple[str, ...]] = {}
    for p in form.practice_list():
        key = alias_key(p.as_written)
        if p.resolved and key and p.abbreviation not in chosen.get(key, ()):
            chosen[key] = (*chosen.get(key, ()), p.abbreviation)
    return chosen


def _without_not_done(
    matches: PracticeMatches, not_done: frozenset[str], kinds: list[str]
) -> PracticeMatches:
    """`matches` without the practices the laboratory does not do; a study
    left with none goes to `kinds`, as written. A candidate list keeps the
    others (a person still picks among them)."""

    def gone(name: str) -> None:
        if name not in kinds:
            kinds.append(name)

    done = [m for m in matches.matched if m.abbreviation not in not_done]
    kept = {m.as_written for m in done}
    for m in matches.matched:
        if m.as_written not in kept:
            gone(m.as_written)
    ambiguous: list[tuple[str, tuple[dict, ...]]] = []
    dropped: set[str] = set()
    for name, candidates in matches.ambiguous:
        left = tuple(c for c in candidates if c.get("abbreviation") not in not_done)
        if left:
            ambiguous.append((name, left))
        else:
            dropped.add(name)
            gone(name)
    return replace(
        matches,
        matched=tuple(done),
        ambiguous=tuple(ambiguous),
        unmatched=tuple(n for n in matches.unmatched if n not in dropped),
    )


INSURER_NOTES_HINT = (
    "El sistema le agrega a tu mensaje, tal cual, lo que se cobra aparte con esta cobertura y su "
    "aviso: no los repitas ni los resumas."
)


NOT_OFFERED_HINT = (
    "Los de not_offered no los hace el laboratorio: decí solo «No hacemos …», nombrándolos, sin "
    "explicar qué pasa con ese estudio, y en el mismo mensaje escribí la pregunta del dato que "
    "falta, aunque llames ask. Si la pregunta habla de los estudios, nombrá los que sí hacemos o "
    "decí «los estudios», nunca un «la» o un «lo» solo."
)


def _not_offered_result(kinds: list[str]) -> dict:
    return {"not_offered": kinds, "not_offered_hint": NOT_OFFERED_HINT}


def _practice_known(matches: PracticeMatches) -> dict:
    """A lookup's answer about one study: its nomenclator name, known with
    several variants (ADR 0071), or a `did_you_mean` to ask the patient
    about (ADR 0068)."""
    if matches.matched:
        match = matches.matched[0]
        if len(matches.matched) > 1:
            # A study that is several practices (ADR 0079) goes by its own name.
            return {"practice_known": True, "practice": match.as_written}
        return {"practice_known": True, "practice": match.name or match.as_written}
    if matches.ambiguous:
        # We do it; which of its variants is a person's call (ADR 0073).
        return {
            "practice_known": True,
            "practice": matches.ambiguous[0][0],
            "several_variants": True,
            "hint": "Lo hacemos; la variante la elige una persona del laboratorio. No le "
            "preguntes cuál. Si se lo quiere hacer, anotalo con record_practices.",
        }
    if matches.suggestions:
        return {"practice_known": False, "did_you_mean": matches.suggestions[0][1]}
    return {"practice_known": False}


def practice_names(validated_data: dict | None, form: IntakeForm) -> list[str]:
    """The studies as the patient reads them in the summary and the closing:
    an order's lines as the order wrote them («TSH», «CT»), even when the
    matcher forgave a spelling (ADR 0068) or an operator chose the practice
    (ADR 0073) — the dossier shows LabWin's names (ADR 0081 amendment). A
    study that is several practices («UROCULTIVO» = RDC + TIP + ATB, ADR
    0079) is named once. Without an order (a walk-in) each study by its
    nomenclator name, as written otherwise. Each practice once: a line whose practices an
    earlier line already brought (RTO DE COLONIAS under UROCULTIVO) is not
    listed again, and the alta sends each abbreviation once too."""
    return list(dict.fromkeys(label for label, _ in _study_lines(validated_data, form)))


def particular_prices(
    form: IntakeForm, prices: dict[str, ParticularPrice]
) -> list[tuple[str, int]] | None:
    """A walk-in's studies as (list name, amount) when every one is exactly a
    priced set (ADR 0096 amendment 2026-10-26); None when one has no price,
    and the closing just leaves it out: the patient did not ask, so no
    hand-off."""
    priced: dict[str, tuple[str, int]] = {}
    for _, abbreviations in _study_lines(None, form):
        if not abbreviations or None in abbreviations:
            return None
        key = prices_key(a for a in abbreviations if a)
        price = prices.get(key)
        if price is None:
            return None
        # «TSH» and «tirotrofina» are one study, quoted once.
        priced.setdefault(key, (price.written, price.amount))
    return list(priced.values()) or None


def study_practices(validated_data: dict | None, form: IntakeForm) -> list[tuple[str, str | None]]:
    """(study as listed, abbreviation) for each practice of the listed
    studies: the closing's days and results speak of «Urocultivo», the study
    the patient sees, not of its parts (ADR 0081). Only practices LabWin
    knows: the catalog's timing is keyed by abbreviation."""
    return [
        (label, abbrev) for label, practices in _study_lines(validated_data, form)
        for abbrev in practices if abbrev
    ]  # fmt: skip


def export_practices(validated_data: dict | None, form: IntakeForm) -> list[tuple[str, str | None]]:
    """(study as listed, abbreviation or None) for each practice, for the
    LabWin TXT (ADR 0109): a practice without its LabWin code stays None so
    the export holds the order instead of dropping the line."""
    return [
        (label, abbrev) for label, practices in _study_lines(validated_data, form)
        for abbrev in practices
    ]  # fmt: skip


def _study_lines(
    validated_data: dict | None, form: IntakeForm
) -> list[tuple[str, list[str | None]]]:
    """The listed studies in reading order, each with its abbreviations."""
    gated = (validated_data or {}).get("practices")
    if isinstance(gated, list) and gated:
        # An order's line is listed as the order wrote it, not by LabWin's
        # name: «TSH», not «Tirotrofina plasmatica - RIA» (ADR 0081 amendment).
        rows = [
            (
                str(p.get("as_written") or "").strip(),
                p.get("abbreviation"),
                str(p.get("as_written") or p.get("name") or "").strip(),
            )
            for p in gated
            if isinstance(p, dict)
            and p.get("status") not in ("skipped", "removed", "not_offered")
            and (p.get("name") or p.get("as_written"))
        ]
    else:
        rows = [
            (p.as_written.strip(), p.abbreviation, (p.name or p.label()).strip())
            for p in form.practice_list()
            if not is_administrative_practice(p.as_written, p.abbreviation)
        ]
    lines: dict[str, list[tuple[str, str | None, str]]] = {}
    for as_written, abbrev, name in rows:
        abbrev = str(abbrev or "").strip() or None
        lines.setdefault(as_written or name, []).append((abbrev or name, abbrev, name))
    shown: set[str] = set()
    out: list[tuple[str, list[str | None]]] = []
    for as_written, practices in lines.items():
        keys = {key for key, _, _ in practices}
        if keys <= shown:
            continue
        shown |= keys
        if len(keys) > 1:
            out.append((as_written, list(dict.fromkeys(a for _, a, _ in practices))))
        else:
            out.extend((name, [abbrev]) for _, abbrev, name in practices[:1])
    return out


def _picked_address(candidates: list[dict], value: str) -> dict | None:
    """The listed address the patient picked: the one written whole, else the
    only one it is the start of («52 SAN MARTIN 300» for «52 SAN MARTIN 300,
    Avellaneda, Buenos Aires»; the model shortened a tapped option, 2026-10-28)."""
    wanted = normalize(value)
    if not wanted:
        return None
    exact = [c for c in candidates if normalize(c["place"]["normalized"]) == wanted]
    if exact:
        return exact[0]
    started = [
        c for c in candidates if normalize(c["place"]["normalized"]).split(",")[0].strip() == wanted
    ]
    return started[0] if len(started) == 1 else None


def tool_result_block(tool_use_id: str, result: dict, is_error: bool) -> dict:
    """Shape one result for the Messages API."""
    block = {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": json.dumps(result, ensure_ascii=False),
    }
    if is_error:
        block["is_error"] = True
    return block
