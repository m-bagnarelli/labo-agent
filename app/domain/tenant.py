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


class Tenant(BaseModel):
    """A laboratory using the agent. Owns WhatsApp identity and sedes."""

    id: str
    name: str
    # How the assistant introduces itself in the welcome; the lab name if empty.
    assistant_name: str = ""
    wa_phone_number_id: str | None = None
    sedes: list[Sede] = []

    @property
    def assistant(self) -> str:
        return self.assistant_name.strip() or self.name

    def get_sede(self, sede_id: str) -> Sede | None:
        return next((s for s in self.sedes if s.id == sede_id), None)
