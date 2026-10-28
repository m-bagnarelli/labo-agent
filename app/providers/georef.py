"""Georef: the Argentine state's address API (ADR 0107).

Locates an address given apart from its locality: Georef ignores a locality
written inside the address («Rivadavia 12000, CABA» comes back in Cañuelas),
so the locality is resolved first — to its partido, or to the city for
Buenos Aires — and the address is searched inside it. An address Georef
lacks still has the locality's centroid.

Every failure (timeout, HTTP error, a body that is not the expected JSON)
is `GeorefUnavailable`; callers hand off instead of guessing. Addresses are
patient data: never log them.
"""

import logging
import math
import re
from dataclasses import dataclass

import httpx
import structlog

from app.providers.knowledge import normalize

log = structlog.get_logger(__name__)

CABA_PROVINCE_ID = "02"
_CABA_NAME = "Ciudad Autónoma de Buenos Aires"
# How people write the city; Georef finds none of these as a locality
# («Capital Federal» → nothing, «Caba» → Cabal, Caballito).
_CABA_ALIASES = frozenset(
    {
        "caba",
        "capital",
        "capital federal",
        "cap fed",
        "ciudad de buenos aires",
        "ciudad autonoma de buenos aires",
        "buenos aires capital",
    }
)


class GeorefUnavailable(RuntimeError):
    """Georef did not answer, or answered something we cannot read."""


def _point(where) -> tuple[float, float] | None:
    """A centroid or location Georef gave, when it is a real point."""
    if not isinstance(where, dict):
        return None
    lat, lon = where.get("lat"), where.get("lon")
    if not isinstance(lat, int | float) or not isinstance(lon, int | float):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return float(lat), float(lon)


def _unreadable(resource: str) -> GeorefUnavailable:
    log.warning("georef.unreadable", resource=resource)
    return GeorefUnavailable(resource)


@dataclass(frozen=True)
class Area:
    """Where an address is searched: a partido (`department_id`) or, for
    Buenos Aires city, the province. `lat`/`lon` is its centroid."""

    name: str
    department_id: str | None
    province_id: str
    lat: float
    lon: float


@dataclass(frozen=True)
class Located:
    """One address Georef found, spelled its way («AV CALCHAQUI 4666,
    Quilmes, Buenos Aires»)."""

    normalized: str
    lat: float
    lon: float


class _DropGeorefRequests(logging.Filter):
    """httpx logs every request URL at INFO; a Georef URL carries the
    address in its query string, so those lines never reach the logs."""

    def __init__(self, base_url: str):
        super().__init__()
        self._base = base_url

    def filter(self, record: logging.LogRecord) -> bool:
        return self._base not in str(record.args) and self._base not in str(record.msg)


def _alias_key(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", normalize(text)).split())


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line (great-circle) distance between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(math.sqrt(h))


class GeorefClient:
    def __init__(self, client: httpx.AsyncClient, *, base_url: str, timeout_seconds: float):
        self._client = client
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds
        httpx_log = logging.getLogger("httpx")
        if not any(
            isinstance(f, _DropGeorefRequests) and f._base == self._base for f in httpx_log.filters
        ):
            httpx_log.addFilter(_DropGeorefRequests(self._base))

    async def _get(self, resource: str, params: dict) -> dict:
        try:
            response = await self._client.get(
                f"{self._base}/{resource}", params=params, timeout=self._timeout
            )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("georef.unavailable", resource=resource, error=type(exc).__name__)
            raise GeorefUnavailable(resource) from exc
        if not isinstance(body, dict):
            raise _unreadable(resource)
        return body

    async def areas(self, locality: str, near: tuple[float, float] | None = None) -> list[Area]:
        """Where `locality` can be: a locality or a partido with exactly that
        name (accents and case aside), nearest to `near` first. Buenos Aires
        city by any of its usual names is the province itself."""
        key = normalize(locality)
        if not key:
            return []
        if _alias_key(locality) in _CABA_ALIASES:
            return await self._caba()
        try:
            areas = await self._named("localidades", locality, key)
            if not areas:
                areas = await self._named("departamentos", locality, key)
        except (KeyError, TypeError, AttributeError) as exc:
            raise _unreadable("areas") from exc
        if near is not None:
            areas.sort(key=lambda area: distance_km(near, (area.lat, area.lon)))
        return areas

    async def _caba(self) -> list[Area]:
        body = await self._get(
            "provincias", {"id": CABA_PROVINCE_ID, "campos": "id,nombre,centroide"}
        )
        try:
            point = _point(body["provincias"][0]["centroide"])
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise _unreadable("provincias") from exc
        if point is None:
            raise _unreadable("provincias")
        return [Area(_CABA_NAME, None, CABA_PROVINCE_ID, *point)]

    async def _named(self, resource: str, locality: str, key: str) -> list[Area]:
        is_locality = resource == "localidades"
        fields = "id,nombre,centroide,provincia.id" + (",departamento.id" if is_locality else "")
        body = await self._get(
            resource, {"nombre": locality, "exacto": "true", "max": 20, "campos": fields}
        )
        areas = []
        for row in body[resource]:
            if normalize(row["nombre"]) != key:
                continue
            province = row["provincia"]["id"]
            department = row["departamento"]["id"] if is_locality else row["id"]
            point = _point(row["centroide"])
            if point is None:
                raise _unreadable(resource)
            areas.append(
                Area(
                    name=row["nombre"],
                    # Inside the city Georef's partidos are comunas: search the
                    # whole city, a barrio's comuna may not hold the address.
                    department_id=None if province == CABA_PROVINCE_ID else department,
                    province_id=province,
                    lat=point[0],
                    lon=point[1],
                )
            )
        return areas

    async def addresses(self, address: str, area: Area) -> list[Located]:
        """The addresses matching «street number» inside `area`, one per
        spelling: several streets can share a name («140 SAN MARTIN» and «52
        SAN MARTIN» in Quilmes) and the person has to pick."""
        if not address.strip():
            return []
        params = {"direccion": address, "max": 10, "campos": "nomenclatura,ubicacion"}
        if area.department_id:
            params["departamento"] = area.department_id
        else:
            params["provincia"] = area.province_id
        body = await self._get("direcciones", params)
        found: dict[str, Located] = {}
        try:
            for row in body["direcciones"]:
                where = row["ubicacion"]
                spelling = row["nomenclatura"]
                if not isinstance(where, dict) or not isinstance(spelling, str):
                    raise _unreadable("direcciones")
                # No coordinates, or impossible ones: not a place to go to.
                point = _point(where)
                if point is not None:
                    found.setdefault(spelling, Located(spelling, *point))
        except (KeyError, TypeError, AttributeError) as exc:
            raise _unreadable("direcciones") from exc
        return list(found.values())
