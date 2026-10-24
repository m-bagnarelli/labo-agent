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
            # has to be built explicitly. Every read — the gate tables, the
            # write's verify — comes through here, and none of them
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
        """Create a protocol, verifying an exact prior write on retries.

        `verify_first` is retry-only and has no default. POST /Pacientes is
        non-idempotent, so a retry may reuse a protocol only when one result
        proves the same patient and the same complete determination set. An
        absent, ambiguous, malformed, or failed verification is not evidence
        that the previous POST did not land; it raises instead of posting a
        possible duplicate. The caller hands that failure to a person.
        """
        if str(payload.get("TipoDoc")) != str(tipo_doc) or str(payload.get("HClin")) != str(hclin):
            raise LabWinError("labwin write and verification patient identity do not match")

        if verify_first:
            existing = await self.find_matching_order(
                tipo_doc,
                hclin,
                [str(row.get("Abrev") or "") for row in payload.get("Determinaciones") or []],
            )
            log.info("labwin.order_reused", numero=existing["Numero"])
            sucursal = str(existing.get("Sucursal") or "0")
            suc_numero = str(existing.get("Suc_Numero") or sucursal)
            return {
                "Numero": str(existing["Numero"]),
                "Sucursal": sucursal,
                "Suc_Numero": suc_numero,
                "reused": True,
            }
        return await self.create_order(payload)

    async def find_matching_order(
        self, tipo_doc: str, hclin: str, determinaciones: list[str]
    ) -> dict:
        """Find exactly one prior protocol matching patient and all practices.

        A successful `State: Ok` envelope is required. A missing result is
        ambiguous after a non-idempotent POST: it cannot prove the write was
        rejected, so callers must not create again.
        """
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
        if data.get("State") != "Ok":
            message = data.get("Message") or data.get("State") or "missing State"
            raise LabWinError(f"labwin order verification failed: {message}")

        rows = data.get("RecordSet")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise LabWinError("labwin returned a malformed RecordSet during order verification")

        expected = sorted(determinaciones)
        if not expected or any(not abbreviation for abbreviation in expected):
            raise LabWinError(
                "labwin order verification requires complete determination abbreviations"
            )

        matches = []
        for row in rows:
            if row.get("TipoDoc") != tipo_doc or row.get("HClin") != hclin:
                continue
            entries = row.get("Determinaciones")
            if not isinstance(entries, list):
                continue
            abbreviations = [
                entry.get("Abrev")
                for entry in entries
                if isinstance(entry, dict) and isinstance(entry.get("Abrev"), str)
            ]
            if len(abbreviations) != len(entries) or sorted(abbreviations) != expected:
                continue
            matches.append(row)

        if len(matches) != 1:
            raise LabWinError(
                "labwin could not uniquely verify a prior order with the same patient and determinations"
            )

        match = matches[0]
        try:
            int(match["Numero"])
        except (KeyError, TypeError, ValueError) as exc:
            raise LabWinError(f"labwin returned a non-numeric Numero: {exc}") from exc
        return match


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
