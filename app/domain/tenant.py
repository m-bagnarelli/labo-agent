"""Tenant hierarchy: a tenant (laboratory) owns one or more sedes (branches).

Pure domain models, no I/O except `Sede.labwin_token()`, which reads the
environment at call time (ADR 0094). Multi-tenant from day one even though a single
tenant operates today (AGENTS.md principle 6).
"""

import os
import re
from typing import Any, Literal

from pydantic import BaseModel, field_validator, model_validator

# The variable a sede's LabWin token is read from (ADR 0094). The prefix keeps a
# tenants file from naming another secret (the Anthropic key, Meta's token) and
# sending it as a bearer to the sede's `labwin_base_url`.
_LABWIN_TOKEN_ENV = re.compile(r"^LABWIN_TOKEN_[A-Z0-9_]+$")

# A file the panel bundle ships (`admin-ui/public/`): a relative path, never a URL or a way out of the bundle.
_PORTAL_LOGO = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_-][A-Za-z0-9_./-]*\.(png|svg|webp|jpg|jpeg)$")


class Sede(BaseModel):
    """A laboratory branch with its own LabWin connection."""

    id: str
    name: str
    labwin_base_url: str
    # The environment variable holding the LabWin bearer token (ADR 0094),
    # e.g. ``LABWIN_TOKEN_DRALORENZATTI_QO``; empty: no token (the mock, while
    # ``MOCK_LABWIN_BEARER_TOKEN`` is unset on it).
    labwin_bearer_token_env: str = ""
    address: str = ""
    opening_hours: str = ""

    @model_validator(mode="before")
    @classmethod
    def _no_token_in_the_file(cls, data: Any) -> Any:
        """The token itself never lives in the committed file (ADR 0094): an
        empty legacy ``labwin_bearer_token`` is dropped, a value is an error."""
        if isinstance(data, dict) and "labwin_bearer_token" in data:
            data = dict(data)
            if data.pop("labwin_bearer_token"):
                raise ValueError(
                    "labwin_bearer_token must not hold a token: put it in an environment "
                    "variable LABWIN_TOKEN_<...> and name it in labwin_bearer_token_env"
                )
        return data

    @field_validator("labwin_bearer_token_env")
    @classmethod
    def _token_variable_name(cls, value: str) -> str:
        value = value.strip()
        if value and not _LABWIN_TOKEN_ENV.fullmatch(value):
            raise ValueError("labwin_bearer_token_env must look like LABWIN_TOKEN_<SLUG>")
        return value

    def labwin_token(self) -> str | None:
        """The bearer token, read from the environment at call time; None
        when the sede names no variable or the variable is unset or empty."""
        if not self.labwin_bearer_token_env:
            return None
        return os.environ.get(self.labwin_bearer_token_env) or None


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
    # Whether the laboratory has LabWin's API module (ADR 0100). True (the
    # default) keeps today's behavior: the bot writes the order over the API.
    # False is the preingreso mode: the bot validates and prepares the order but
    # never writes it, and reception loads it in LabWin by hand.
    has_labwin_api: bool = True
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

    def will_write(self, paused: bool) -> bool:
        """Whether an order for this lab is written to LabWin (ADR 0100/0101):
        only when the lab has the API and writes are not paused. False takes the
        preingreso path \u2014 validate, prepare, and let reception load by hand."""
        return self.has_labwin_api and not paused

    def writes_blocked_reason(self, paused: bool) -> str | None:
        """Why no write goes out, or None when one does (ADR 0100/0101). The one
        place that names it, so the audit status, the closing and the transition
        cannot drift apart: `preingreso` wins over `paused` because a laboratory
        without the API prepares the order for reception whether or not the brake
        is on."""
        if not self.has_labwin_api:
            return "preingreso"
        if paused:
            return "paused"
        return None

    @property
    def sole_sede(self) -> Sede | None:
        """The sede, when the lab has only one: a request takes it unasked."""
        return self.sedes[0] if len(self.sedes) == 1 else None
