"""LabWin (Biodata) REST client — read-only (F2).

One instance per sede connection (base_url + optional bearer). Reads use the
documented GET-with-JSON-body form (docs/labwin-api.md); nothing here writes.
F2 needs exactly two reads so far: patient lookup by TipoDoc+HClin (used to
avoid duplicate patients before the F3 intake) and later ObraSoc/Nomen gates.

Failures never escape as raw httpx exceptions: everything becomes LabWinError,
which the inbound service converts into either a graceful "lookup unavailable"
(reads are best-effort in F2 — the flow continues without them) or a human
handoff.
"""

import httpx
import structlog

log = structlog.get_logger(__name__)


class LabWinError(RuntimeError):
    """A LabWin read failed. `retryable` mirrors HTTP semantics (5xx/network
    yes, 4xx no)."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class LabWinProvider:
    """Read-only client for one sede's LabWin instance."""

    def __init__(
        self,
        base_url: str,
        bearer_token: str | None = None,
        timeout: float = 5.0,
        client: httpx.AsyncClient | None = None,
    ):
        self._base_url = base_url.rstrip("/")
        self._bearer_token = bearer_token
        self._timeout = timeout
        self._client = client

    async def _get(self, payload: dict) -> dict:
        headers = {}
        if self._bearer_token:
            headers["Authorization"] = f"Bearer {self._bearer_token}"
        client = self._client or httpx.AsyncClient(timeout=self._timeout)
        try:
            response = await client.get(self._base_url, json=payload, headers=headers)
        except httpx.RequestError as exc:  # unreachable LAN/host: worth retrying later
            raise LabWinError(f"labwin unreachable: {exc}", retryable=True) from exc
        finally:
            if self._client is None:
                await client.aclose()

        if response.status_code >= 500 or response.status_code == 429:
            raise LabWinError(
                f"labwin {response.status_code}: {response.text}", retryable=True
            )
        if response.status_code >= 400:
            raise LabWinError(f"labwin rejected {response.status_code}: {response.text}")
        return response.json()

    async def find_patient(self, tipo_doc: str, hclin: str) -> bool:
        """Whether a patient with that document already exists (identity =
        TipoDoc+HClin per docs/labwin-api.md). A generous date window bounds
        nothing relevant for existence; the real API requires the fields."""
        data = await self._get(
            {
                "Table": "Pacientes",
                "TipoDoc": tipo_doc,
                "HClin": hclin,
                "FechaBegin": "20000101",
                "FechaEnd": "20991231",
            }
        )
        exists = data.get("State") == "Ok" and int(data.get("RecordSetCount", 0) or 0) > 0
        log.info("labwin.patient_lookup", tipo_doc=tipo_doc, hclin=hclin, exists=exists)
        return exists
