"""The LabWin 3.65 InterChg TXT a laboratory imports to load our orders (ADR 0109).

Pure: orders in, bytes out, no I/O. The format is the one LabWin uses to move
intakes between sedes: a `;` comment header, the `[Pacientes]` and
`[Determinaciones]` column lists, then `[Data]` with one `P` record per order,
a `D` record per practice and an optional `C` comment. Lines end in CRLF and
the text is Latin-1 unless the laboratory says otherwise.

The column order and the values we do not have come from a real export; every
default lives in the two tables below so they can be corrected in one place
once the laboratory confirms them (docs/assumptions.md).
"""

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

SIGNATURE = "; LabWin 3.65 - InterChg"
CRLF_LITERAL = "{CrLf}"

PACIENTES_COLUMNS: tuple[str, ...] = tuple(
    "Numero;Fecha;Hora;HClin;Nombre;Sexo;FNacim;NDia;Pieza;Mutual;Coseguro;Medico;NumMedico;"
    "NumDeriv;Carnet;Telefono;Direccion;Localidad;Entrega;Bioquimico;Observ;DebeBono;Caratula;"
    "Facturado;FacturaIVA;Exportado;Importado;EnviadoEmail;Web;Urgente;FechUlImp;HorUlImp;"
    "VecesImp;Sucursal;ADomicilio;Origen;Diagnostico;Email;PorEMail;NClin;NumBono;Total;Pagado;"
    "WebPassWord;Debe;ImportNumOrig;NumAutoriz;FechaPresc;FlagClinica;Segna;Retirado;Tubos;"
    "Diagnostico2;NombreDePila;Apellido;TipoDoc;FechaAuto;Afiliacion;FechaAtenc;Internado;FUM;"
    "Peso;Altura;HAyuno;Extraccion;NumEnvio;Celular;PorCelular;EnviadoCelular;PorCloud;IDTurno;"
    "IDOtroSistema;ExportadoPDF;EnviadoWhatsApp;MontoCoseguro;EnviarWhatsApp".split(";")
)

DETERMINACIONES_COLUMNS: tuple[str, ...] = tuple(
    "Numero;Sucursal;Abrev;Operador;Impreso;FactuImpreso;Facturar;Informar;TrajoMuestra;Cargado;"
    "Validado;AutoVal;Modificado;Orden;EnLaOrden;NumTubo;NumBono;Nota;Autoriz;Result".split(";")
)

# What a `P` record carries where we have no value: the orders that reached the
# sample's laboratory from another sede through this same file (sucursal 11).
# Every value is an assumption until the laboratory confirms it.
PACIENTES_DEFAULTS: dict[str, str] = {
    "Numero": "", "Fecha": "", "Hora": "", "HClin": "", "Nombre": "", "Sexo": "0",
    "FNacim": "", "NDia": "", "Pieza": "", "Mutual": "", "Coseguro": "", "Medico": "",
    "NumMedico": "", "NumDeriv": "", "Carnet": "", "Telefono": "", "Direccion": "",
    "Localidad": "", "Entrega": "", "Bioquimico": "0", "Observ": "", "DebeBono": "0",
    "Caratula": "0", "Facturado": "0", "FacturaIVA": "0", "Exportado": "0", "Importado": "1",
    "EnviadoEmail": "0", "Web": "", "Urgente": "0", "FechUlImp": "", "HorUlImp": "",
    "VecesImp": "0", "Sucursal": "0", "ADomicilio": "0", "Origen": "", "Diagnostico": "",
    "Email": "", "PorEMail": "0", "NClin": "", "NumBono": "", "Total": "0", "Pagado": "0",
    "WebPassWord": "", "Debe": "0", "ImportNumOrig": "", "NumAutoriz": "", "FechaPresc": "",
    "FlagClinica": "0", "Segna": "0", "Retirado": "0", "Tubos": "", "Diagnostico2": "",
    "NombreDePila": "", "Apellido": "", "TipoDoc": "0", "FechaAuto": "", "Afiliacion": "",
    "FechaAtenc": "", "Internado": "0", "FUM": "", "Peso": "", "Altura": "", "HAyuno": "",
    "Extraccion": "0", "NumEnvio": "", "Celular": "", "PorCelular": "0", "EnviadoCelular": "0",
    "PorCloud": "1", "IDTurno": "", "IDOtroSistema": "", "ExportadoPDF": "",
    "EnviadoWhatsApp": "", "MontoCoseguro": "0", "EnviarWhatsApp": "1",
}  # fmt: skip

# What a `D` record carries where we have no value, from the same rows, except
# `TrajoMuestra`: the patient brings the sample after the order is loaded.
DETERMINACIONES_DEFAULTS: dict[str, str] = {
    "Numero": "", "Sucursal": "0", "Abrev": "", "Operador": "0", "Impreso": "0",
    "FactuImpreso": "0", "Facturar": "1", "Informar": "1", "TrajoMuestra": "0", "Cargado": "0",
    "Validado": "0", "AutoVal": "0", "Modificado": "0", "Orden": "", "EnLaOrden": "1",
    "NumTubo": "", "NumBono": "0", "Nota": "", "Autoriz": "0", "Result": "",
}  # fmt: skip

assert tuple(PACIENTES_DEFAULTS) == PACIENTES_COLUMNS
assert tuple(DETERMINACIONES_DEFAULTS) == DETERMINACIONES_COLUMNS

# Characters WhatsApp and vision produce that Latin-1 lacks, by their closest form.
_PUNCTUATION = str.maketrans(
    {"‘": "'", "’": "'", "‚": ",", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", " ": " "}
)


@dataclass(frozen=True)
class ExportHeader:
    """The comment header: the lab's `;M` lines, the batch's range and the
    `;T`/`;S` values copied from the lab's own export (meaning unknown)."""

    lab_lines: tuple[str, ...]
    since: datetime
    until: datetime
    kind: str = "P"
    s: str = "5"


@dataclass(frozen=True)
class ExportPractice:
    """A practice of the order; `abrev` is the lab's LabWin code, None when unmapped."""

    name: str
    abrev: str | None


@dataclass(frozen=True)
class ExportOrder:
    """One confirmed order, already mapped to the laboratory's LabWin codes.

    `sucursal` 0 is the lab's own numbering (`Numero` alone); any other value
    numbers the order as coming from that sede (`<sucursal>-<numero>`).
    `mutual` None is an insurer without a LabWin code.
    """

    numero: int
    sucursal: int
    created_at: datetime
    hclin: str
    full_name: str
    surname: str
    given_names: str
    mutual: str | None
    practices: tuple[ExportPractice, ...]
    external_id: str
    sex: str = "0"
    birth_date: date | None = None
    credential: str = ""
    phone: str = ""
    doctor: str = ""
    prescribed_on: date | None = None
    home_visit: bool = False
    origin: str = ""
    comment: str | None = None


@dataclass
class Interchg:
    """A parsed file: comment lines, both column lists and the data records.
    A record is `(kind, fields)`; a `C` record's fields is its one text."""

    comments: list[str]
    pacientes_columns: tuple[str, ...]
    determinaciones_columns: tuple[str, ...]
    records: list[tuple[str, list[str]]] = field(default_factory=list)


def held_reasons(order: ExportOrder) -> list[str]:
    """Why the order cannot go in the file, or [] when it can (ADR 0109).
    LabWin codes are never guessed: a person maps them first."""
    reasons = []
    if not order.practices:
        reasons.append("no practices")
    reasons += [f"practice without LabWin code: {p.name}" for p in order.practices if not p.abrev]
    if not order.mutual:
        reasons.append("insurer without LabWin code")
    return reasons


def render(header: ExportHeader, orders: Iterable[ExportOrder], encoding: str = "latin-1") -> bytes:
    """The file for these orders. An order with a held reason is a caller bug:
    it raises instead of writing a record with an invented code."""
    records: list[tuple[str, list[str]]] = []
    for order in orders:
        if reasons := held_reasons(order):
            raise ValueError(f"order {order.external_id} is held: {'; '.join(reasons)}")
        records.append(("P", _patient(order)))
        records += [("D", _practice(order, i, p)) for i, p in enumerate(order.practices, 1)]
        if order.comment and order.comment.strip():
            records.append(("C", [_comment(order.comment)]))
    comments = [
        SIGNATURE,
        *(f";M {line}" for line in header.lab_lines),
        f";D {_stamp(header.since)}",
        f";H {_stamp(header.until)}",
        f";T {header.kind}",
        f";S {header.s}",
    ]
    return serialize(
        Interchg(comments, PACIENTES_COLUMNS, DETERMINACIONES_COLUMNS, records), encoding
    )


def serialize(parsed: Interchg, encoding: str = "latin-1") -> bytes:
    """Write a file line by line, CRLF after every line; fields are written as
    given (`render` already cleaned them)."""
    lines = [
        *parsed.comments,
        "[Pacientes]",
        ";".join(parsed.pacientes_columns),
        "[Determinaciones]",
        ";".join(parsed.determinaciones_columns),
        "[Data]",
        *(f"{kind} {';'.join(fields)}" for kind, fields in parsed.records),
    ]
    return "".join(f"{line}\r\n" for line in lines).encode(encoding)


def parse(data: bytes, encoding: str = "latin-1") -> Interchg:
    """Read a file back into its parts, for tests and for checking a real export."""
    lines = data.decode(encoding).split("\r\n")
    if lines and lines[-1] == "":
        lines.pop()
    comments = [line for line in lines if line.startswith(";")]
    pacientes = lines[lines.index("[Pacientes]") + 1]
    determinaciones = lines[lines.index("[Determinaciones]") + 1]
    records = []
    for line in lines[lines.index("[Data]") + 1 :]:
        kind, _, rest = line.partition(" ")
        records.append((kind, [rest] if kind == "C" else rest.split(";")))
    return Interchg(
        comments, tuple(pacientes.split(";")), tuple(determinaciones.split(";")), records
    )


def _patient(order: ExportOrder) -> list[str]:
    numero = f"{order.sucursal}-{order.numero}" if order.sucursal else str(order.numero)
    surname, given = _clean(order.surname), _clean(order.given_names)
    name = f"{surname},{given}" if surname and given else _clean(order.full_name)
    day = _day(order.created_at.date())
    values = {
        **PACIENTES_DEFAULTS,
        "Numero": numero,
        "Fecha": day,
        "Hora": order.created_at.strftime("%H:%M"),
        "HClin": order.hclin,
        "Nombre": name.upper(),
        "Sexo": order.sex,
        "FNacim": _day(order.birth_date),
        "Mutual": order.mutual or "",
        "Medico": order.doctor,
        "Carnet": order.credential,
        "Telefono": order.phone,
        "Sucursal": str(order.sucursal),
        "ADomicilio": "1" if order.home_visit else "0",
        "Origen": order.origin,
        "ImportNumOrig": numero,
        "FechaPresc": _day(order.prescribed_on),
        "NombreDePila": given,
        "Apellido": surname,
        "FechaAtenc": day,
        "IDOtroSistema": order.external_id,
    }
    return [_clean(values[column]) for column in PACIENTES_COLUMNS]


def _practice(order: ExportOrder, position: int, practice: ExportPractice) -> list[str]:
    values = {
        **DETERMINACIONES_DEFAULTS,
        "Numero": str(order.numero),
        "Sucursal": str(order.sucursal),
        "Abrev": practice.abrev or "",
        "Orden": str(position),
    }
    return [_clean(values[column]) for column in DETERMINACIONES_COLUMNS]


def _clean(value: str) -> str:
    """One field: no separator, no line break, only characters Latin-1 has."""
    value = value.replace(";", ",").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return _latin1(value).strip()


def _comment(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(";", ",")
    return CRLF_LITERAL.join(_latin1(line) for line in text.split("\n"))


def _latin1(text: str) -> str:
    """Latin-1 keeps ñ and accents; anything else becomes its closest form
    (’ → ', Ŵ → W) or goes (emoji), so a field never breaks the file."""
    out = []
    for char in text.translate(_PUNCTUATION):
        if ord(char) < 256:
            out.append(char)
            continue
        base = "".join(c for c in unicodedata.normalize("NFKD", char) if ord(c) < 128)
        out.append(base)
    return "".join(out)


def _day(value: date | None) -> str:
    return value.strftime("%d-%m-%Y") if value else ""


def _stamp(moment: datetime) -> str:
    return moment.strftime("%d-%m-%Y|%H:%M")
