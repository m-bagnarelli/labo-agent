"""Tenant hierarchy: a tenant (laboratory) owns one or more sedes (branches).

Pure domain models, no I/O. Multi-tenant from day one even though a single
tenant operates today (AGENTS.md principle 6).
"""

from pydantic import BaseModel


class Sede(BaseModel):
    """A laboratory branch with its own LabWin connection."""

    id: str
    name: str
    labwin_base_url: str
    labwin_bearer_token: str | None = None
    address: str = ""
    opening_hours: str = ""


class WhatsAppNumber(BaseModel):
    """A number the laboratory is reached on (ADR 0089). ``sede`` names one of
    the laboratory's sede ids for a sede line; empty is the central line."""

    phone_number_id: str
    waba_id: str = ""
    display_phone: str = ""
    sede: str | None = None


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
    wa_numbers: list[WhatsAppNumber] = []
    sedes: list[Sede] = []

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
