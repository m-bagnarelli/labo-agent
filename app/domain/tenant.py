"""Tenant hierarchy: a tenant (laboratory) owns one or more sedes (branches).

Pure domain models, no I/O. Multi-tenant from day one even though a single
tenant operates today (AGENTS.md principle 6). Orders leave as the InterChg TXT
the laboratory imports (ADR 0109); nothing here connects to LabWin.
"""

import re
from typing import Literal

from pydantic import BaseModel, field_validator, model_validator

# A file the panel bundle ships (`admin-ui/public/`): a relative path, never a URL or a way out of the bundle.
_PORTAL_LOGO = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_-][A-Za-z0-9_./-]*\.(png|svg|webp|jpg|jpeg)$")


class Sede(BaseModel):
    """A laboratory branch."""

    id: str
    name: str
    address: str = ""
    opening_hours: str = ""


class WhatsAppNumber(BaseModel):
    """A number the laboratory is reached on (ADR 0089). ``sede`` names one of
    the laboratory's sede ids for a sede line; empty is the central line."""

    phone_number_id: str
    waba_id: str = ""
    display_phone: str = ""
    sede: str | None = None


class LabwinTxt(BaseModel):
    """How this laboratory's InterChg TXT is written (ADR 0109).

    `numbering` is ours to choose until the laboratory decides:
    ``sucursal_virtual`` numbers ``<sucursal>-<n>`` as a sede dedicated to the
    agent; ``rango_reservado`` numbers from ``first_number`` in the lab's own
    range. ``kind`` and ``s`` are the export's ``;T``/``;S``, copied as is."""

    lab_lines: list[str] = []
    kind: str = "P"
    s: str = "5"
    encoding: Literal["latin-1", "utf-8"] = "latin-1"
    numbering: Literal["sucursal_virtual", "rango_reservado"]
    sucursal: int = 0
    first_number: int = 1
    # LabWin's «Origen» for our orders; empty until the laboratory names one.
    origin: str = ""
    # True: an operator approves each order before it can go in a file (ADR 0111).
    require_approval: bool = False

    @model_validator(mode="after")
    def _numbering_fits(self) -> "LabwinTxt":
        if self.numbering == "sucursal_virtual" and self.sucursal <= 0:
            raise ValueError("sucursal_virtual needs the sucursal dedicated to the agent (> 0)")
        if self.numbering == "rango_reservado" and self.sucursal != 0:
            raise ValueError("rango_reservado numbers in the lab's own sucursal: leave sucursal 0")
        if self.first_number < 1:
            raise ValueError("first_number must be 1 or more")
        return self


class Tenant(BaseModel):
    """A laboratory using the agent. Owns its WhatsApp numbers and sedes."""

    id: str
    name: str
    # A name the assistant introduces itself by in the welcome; without one it
    # is the laboratory's assistant, unnamed (ADR 0072).
    assistant_name: str = ""
    # The operator panel's name for this lab (login and header, ADR 0084); the title-cased name if empty.
    portal_name: str = ""
    # Hostnames the panel is served on for this lab; the login resolves the lab by Host (ADR 0084).
    portal_hosts: list[str] = []
    # The lab's logo beside its name on the panel's header and login (ADR 0084): a path under
    # `admin-ui/public/`, e.g. ``logos/dralorenzatti.png``; empty shows the name alone.
    portal_logo: str = ""
    wa_numbers: list[WhatsAppNumber] = []
    sedes: list[Sede] = []
    # A particular total above this (whole pesos) may get a bonificación: the
    # bot says so and hands off (the biochemist, 2026-10-24). None: never.
    particular_bonus_from: int | None = None
    # The InterChg TXT (ADR 0109). None: orders are queued but no file can be
    # generated until the laboratory's numbering is set.
    labwin_txt: LabwinTxt | None = None

    @field_validator("portal_logo")
    @classmethod
    def _bundled_logo(cls, value: str) -> str:
        value = value.strip()
        if value and not _PORTAL_LOGO.fullmatch(value):
            raise ValueError("portal_logo must be a relative image path inside admin-ui/public/")
        return value

    @property
    def portal(self) -> str:
        """``LAB DEMO`` → ``Lab Demo`` unless ``portal_name`` says otherwise."""
        return self.portal_name.strip() or " ".join(part.capitalize() for part in self.name.split())

    def get_sede(self, sede_id: str) -> Sede | None:
        return next((s for s in self.sedes if s.id == sede_id), None)

    @property
    def sole_sede(self) -> Sede | None:
        """The sede, when the lab has only one: a request takes it unasked."""
        return self.sedes[0] if len(self.sedes) == 1 else None
