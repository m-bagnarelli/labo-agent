"""Agendas: when a laboratory offers bookable slots, and, for a home-visit
agenda, where it goes and what it charges (ADR 0107).

An agenda answers *when*: weekly rows «día / primer turno / último turno /
lugares por turno», a slot duration, a notice in days and an availability
window. A home-visit agenda adds *where and how much*: the address visits
leave from, distance bands and the insurers whose patients pay nothing.
Pure data and validation; storage lives in `app.repositories.agendas`.
"""

from datetime import time
from enum import StrEnum
from itertools import pairwise

from pydantic import BaseModel, Field, field_validator, model_validator


class AgendaKind(StrEnum):
    HOME_VISIT = "home_visit"


class AgendaHours(BaseModel):
    """One weekly row. `weekday` is Python's: 0 = Monday … 6 = Sunday. Slots
    start at `first` and step by the agenda's duration while they start no
    later than `last`. `places` None = no limit."""

    weekday: int = Field(ge=0, le=6)
    first: time
    last: time
    places: int | None = Field(default=None, ge=1, le=1000)

    @model_validator(mode="after")
    def _ordered(self) -> "AgendaHours":
        if self.last < self.first:
            raise ValueError("the last slot starts before the first one")
        return self


class AgendaRules(BaseModel):
    """What free slots are computed from: an agenda's *when*."""

    slot_minutes: int = Field(ge=5, le=720)
    notice_days: int = Field(default=0, ge=0, le=60)
    window_days: int = Field(ge=0, le=365)
    hours: list[AgendaHours] = Field(default_factory=list)


class Place(BaseModel):
    """A located point: an address Georef found (`exact`), or the centroid of
    the locality it could not find the address in. `written` and `locality`
    are what the person typed; `normalized` is Georef's spelling."""

    written: str = Field(max_length=200)
    locality: str = Field(max_length=100)
    normalized: str = Field(max_length=300)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    exact: bool


class DistanceBand(BaseModel):
    """«Hasta `up_to_km` km → `amount`» in whole pesos."""

    up_to_km: float = Field(gt=0, le=500)
    amount: int = Field(ge=0, le=10_000_000)


class InsurerScheduled(BaseModel):
    """An insurer whose patients book the visit with it, not with the
    laboratory (Método: «llamá al 3754-7777»). `text` is quoted verbatim."""

    key: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1, max_length=300)


class HomeVisit(BaseModel):
    """Where a home-visit agenda leaves from and what it charges. The last
    band is the farthest the laboratory goes. `exempt_insurers` holds
    coverage `name_key`s: their patients pay nothing."""

    origin: Place | None = None
    # The sede the visits belong to (tenant config id): the order is written
    # to it and the closing names it. Empty: the laboratory's only sede.
    sede_id: str = Field(default="", max_length=64)
    bands: list[DistanceBand] = Field(default_factory=list, max_length=20)
    exempt_insurers: list[str] = Field(default_factory=list, max_length=50)
    # Insurers that schedule the visit themselves: the bot books nothing.
    insurer_scheduled: list[InsurerScheduled] = Field(default_factory=list, max_length=20)

    @field_validator("bands")
    @classmethod
    def _increasing(cls, bands: list[DistanceBand]) -> list[DistanceBand]:
        reaches = [band.up_to_km for band in bands]
        if any(b <= a for a, b in pairwise(reaches)):
            raise ValueError("each band must reach farther than the previous one")
        return bands

    @field_validator("exempt_insurers")
    @classmethod
    def _unique(cls, keys: list[str]) -> list[str]:
        return list(dict.fromkeys(key for key in keys if key))

    @field_validator("insurer_scheduled")
    @classmethod
    def _one_per_insurer(cls, rows: list[InsurerScheduled]) -> list[InsurerScheduled]:
        keys = [row.key for row in rows]
        if len(keys) != len(set(keys)):
            raise ValueError("an insurer is listed twice")
        return [row.model_copy(update={"text": row.text.strip()}) for row in rows]

    def scheduling_text(self, insurer_key: str | None) -> str | None:
        """The text for an insurer that books the visit itself, if listed."""
        return next((r.text for r in self.insurer_scheduled if r.key == insurer_key), None)
