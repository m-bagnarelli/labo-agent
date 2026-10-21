"""LabWin (Biodata) REST client — table reads and the create-order write.

One instance per sede connection (base_url + optional bearer). Reads use the
documented GET-with-JSON-body form (docs/labwin-api.md); `fetch_table` (path
form `GET /Table`) serves the gate reads (Nomen, ObraSoc, Medicos, cached in
`services/labwin_tables.py`) and `create_order` posts `/Pacientes`. Nothing
here decides anything: the gates judge the reads, and `services/intake.py`
turns validated data into the write.

Failures never escape as raw httpx exceptions: everything becomes LabWinError,
which the inbound service converts into either a graceful "lookup unavailable"
(reads are best-effort in F2 — the flow continues without them), a human
handoff, or — before any write — a blocked gate.
"""

from datetime import UTC, datetime, timedelta

import httpx
import structlog

log = structlog.get_logger(__name__)

# POST /Pacientes is non-idempotent (docs/labwin-api.md). "Verify before
# retrying" uses this window: if a protocol for the same patient already
# exists within it, the previous attempt landed — reuse its numero instead of
# creating a duplicate (AGENTS.md principle 5).
WRITE_RETRY_VERIFY_DAYS = 1


class LabWinError(RuntimeError):
    """A LabWin read failed. `retryable` mirrors HTTP semantics (5xx/network
    yes, 4xx no)."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class LabWinProvider:
    """Client for one sede's LabWin instance."""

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

    async def _get(self, payload: dict, path: str = "") -> dict:
        headers = {}
        if self._bearer_token:
            headers["Authorization"] = f"Bearer {self._bearer_token}"
        url = f"{self._base_url}/{path.lstrip('/')}" if path else self._base_url
        client = self._client or httpx.AsyncClient(timeout=self._timeout)
        try:
            # `client.get(json=...)` raises TypeError: httpx's convenience
            # helpers refuse a body on GET. LabWin's read contract is "GET
            # optionally with a JSON body" (docs/labwin-api.md), so the request
            # has to be built explicitly. Every read — find_patient, the gate
            # tables, the write's verify — comes through here, and none of them
            # had ever run against a real client until 2026-08-22.
            response = await client.request(
                "GET", url, json=payload, headers=headers, timeout=self._timeout
            )
        except httpx.RequestError as exc:  # unreachable LAN/host: worth retrying later
            raise LabWinError(f"labwin unreachable: {exc}", retryable=True) from exc
        finally:
            if self._client is None:
                await client.aclose()

        if response.status_code >= 500 or response.status_code == 429:
            raise LabWinError(f"labwin {response.status_code}: {response.text}", retryable=True)
        if response.status_code >= 400:
            raise LabWinError(f"labwin rejected {response.status_code}: {response.text}")
        return _json_object(response)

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

    async def fetch_table(self, table: str) -> list[dict]:
        """All rows of one table via the documented path form `GET /Table`
        (docs/labwin-api.md, read form 3). Used by the F3 gates for `Nomen`,
        `ObraSoc` and `Medicos`, whose codes are identical across sedes."""
        data = await self._get({}, path=table)
        if data.get("State") != "Ok":
            message = data.get("Message") or data.get("State")
            raise LabWinError(f"labwin table fetch failed: {message}")
        return data.get("RecordSet", [])

    async def is_mock(self) -> bool:
        """Whether this connection is `mock_labwin`, which answers `/health`
        with `backend: "mock"` (ADR 0069). Anything else — an error, no such
        route, another shape — is a real LabWin: fails closed."""
        try:
            data = await self._get({}, path="health")
        except (LabWinError, ValueError):
            return False
        return isinstance(data, dict) and data.get("backend") == "mock"

    async def _post(self, path: str, payload: dict) -> dict:
        headers = {}
        if self._bearer_token:
            headers["Authorization"] = f"Bearer {self._bearer_token}"
        url = f"{self._base_url}/{path.lstrip('/')}"
        client = self._client or httpx.AsyncClient(timeout=self._timeout)
        try:
            response = await client.post(url, json=payload, headers=headers, timeout=self._timeout)
        except httpx.RequestError as exc:  # unreachable LAN/host: worth retrying later
            raise LabWinError(f"labwin unreachable: {exc}", retryable=True) from exc
        finally:
            if self._client is None:
                await client.aclose()

        if response.status_code >= 500 or response.status_code == 429:
            raise LabWinError(f"labwin {response.status_code}: {response.text}", retryable=True)
        if response.status_code >= 400:
            raise LabWinError(f"labwin rejected {response.status_code}: {response.text}")
        return _json_object(response)

    async def create_order(self, payload: dict) -> dict:
        """POST /Pacientes — create a protocol. **Non-idempotent** per the
        contract: callers must verify existence before retrying (the intake
        does, via `create_order_if_missing`). Returns the assigned
        `{"Numero", "Sucursal", "Suc_Numero"}`."""
        data = await self._post("Pacientes", payload)
        if data.get("State") == "Error" or "Numero" not in data:
            message = data.get("Message") or data.get("State") or "no Numero returned"
            raise LabWinError(f"labwin create order failed: {message}")
        log.info("labwin.order_created", numero=data.get("Numero"))
        return data

    async def create_order_if_missing(
        self, payload: dict, tipo_doc: str, hclin: str, *, verify_first: bool
    ) -> dict:
        """Create a protocol, optionally verifying first that a previous
        attempt did not already create it.

        `verify_first` is **retry-only** and has no default on purpose. The
        check asks "does this patient have a protocol from the last day?" —
        which on a first attempt answers yes for anyone the laboratory served
        at the counter this morning, or who sent another order hours ago. This
        method would then reuse that unrelated number and report success, and
        the practices on the new order would never reach LabWin while the
        patient is told it was registered.

        On a retry the same question is the right one: POST /Pacientes is
        non-idempotent (AGENTS.md principle 5), a previous attempt may have landed
        before the connection dropped, and reusing its numero is what stops a
        duplicate. The looseness that makes it wrong on the first attempt is
        acceptable on a retry, where a protocol from minutes ago is far more
        likely ours than a coincidence.
        """
        if verify_first:
            existing = await self.find_latest_order(tipo_doc, hclin)
            if existing is not None:
                log.info("labwin.order_reused", numero=existing)
                return {"Numero": existing, "Sucursal": "0", "Suc_Numero": "0", "reused": True}
        return await self.create_order(payload)

    async def find_latest_order(self, tipo_doc: str, hclin: str) -> str | None:
        """The most recent protocol number for a patient within the retry
        verification window, or None. Used to detect that a previous
        POST /Pacientes actually landed before retrying (no blind retry)."""
        end = datetime.now(UTC).date()
        begin = end - timedelta(days=WRITE_RETRY_VERIFY_DAYS)
        data = await self._get(
            {
                "Table": "Pacientes",
                "TipoDoc": tipo_doc,
                "HClin": hclin,
                "FechaBegin": begin.strftime("%Y%m%d"),
                "FechaEnd": end.strftime("%Y%m%d"),
            }
        )
        rows = data.get("RecordSet") or []
        try:
            numeros = [int(r["Numero"]) for r in rows if r.get("Numero")]
        except (AttributeError, TypeError, ValueError) as exc:
            # Retrying reads the same rows: no number to reuse, so no write.
            raise LabWinError(f"labwin returned a non-numeric Numero: {exc}") from exc
        if not numeros:
            return None
        return str(max(numeros))


def _json_object(response: httpx.Response) -> dict:
    """The body of a 2xx as a JSON object. Anything else (an HTML error page
    from a proxy, a truncated body) is retryable, like a 5xx: the next try may
    reach LabWin. On `POST /Pacientes` that retry verifies before creating."""
    try:
        data = response.json()
    except ValueError as exc:
        raise LabWinError(
            f"labwin {response.status_code} without a JSON body: {response.text[:200]}",
            retryable=True,
        ) from exc
    if not isinstance(data, dict):
        raise LabWinError(
            f"labwin {response.status_code} returned {type(data).__name__}, not an object",
            retryable=True,
        )
    return data
