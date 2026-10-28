/** The laboratory's bookable agendas and, for a home-visit agenda, where it goes and what it charges (ADR 0107). */

import { request } from "./api";
import { WEEKDAY_NAMES, WEEKDAYS } from "./practices";
import { pesos } from "./prices";

export type AgendaKind = "home_visit";

export const KIND_LABELS: Record<AgendaKind, string> = { home_visit: "Domicilio" };

/** One weekly row. `weekday` 0 = Monday … 6 = Sunday; times «HH:MM» (the API answers «HH:MM:SS»). */
export type AgendaHours = { weekday: number; first: string; last: string; places: number | null };

/** A located point: an address Georef found (`exact`), or the centroid of its locality. */
export type Place = {
  written: string;
  locality: string;
  /** Georef's spelling: what the page shows. */
  normalized: string;
  lat: number;
  lon: number;
  exact: boolean;
};

/** «Hasta `up_to_km` km → `amount`» in whole pesos. */
export type DistanceBand = { up_to_km: number; amount: number };

/** `name` null: the key is no longer in Obras sociales, so its patients would be charged. */
export type ExemptInsurer = { key: string; name: string | null };

/** An insurer whose patients book the visit with it (Método): the bot books nothing and quotes `text`. */
export type InsurerScheduled = { key: string; name: string | null; text: string };

export type HomeVisitOut = {
  origin: Place | null;
  /** The sede the visits belong to: the order is written to it. Empty: the laboratory's only sede. */
  sede_id: string;
  bands: DistanceBand[];
  exempt_insurers: ExemptInsurer[];
  insurer_scheduled: InsurerScheduled[];
};

type AgendaFields = {
  name: string;
  kind: AgendaKind;
  active: boolean;
  slot_minutes: number;
  notice_days: number;
  window_days: number;
  hours: AgendaHours[];
  /** Quoted to the patient as written. */
  patient_text: string;
};

export type AgendaOut = AgendaFields & { id: string; home_visit: HomeVisitOut | null };

export type AgendaIn = AgendaFields & {
  home_visit: {
    origin: Place | null;
    sede_id: string;
    bands: DistanceBand[];
    exempt_insurers: string[];
    insurer_scheduled: { key: string; text: string }[];
  } | null;
};

export type SedeRef = { id: string; name: string };

export type AgendaList = { can_edit: boolean; agendas: AgendaOut[]; sedes: SedeRef[] };

export type LocateResult = {
  /** The addresses Georef found in the locality, each exact. */
  candidates: Place[];
  /** The locality's centroid; null when Georef does not know the locality. */
  area: Place | null;
};

/** The limits the API enforces, checked before sending. */
export const LIMITS = {
  name: 120,
  slotMinutes: [5, 720],
  noticeDays: [0, 60],
  windowDays: [1, 365],
  hours: 50,
  places: 1000,
  patientText: 600,
  bands: 20,
  bandKm: 500,
  bandAmount: 10_000_000,
  exempt: 50,
  scheduled: 20,
  scheduledText: 300,
} as const;

const BASE = "/admin/config/agendas";

export const agendasApi = {
  list(signal?: AbortSignal) {
    return request<AgendaList>(BASE, { signal });
  },
  create(agenda: AgendaIn) {
    return request<AgendaOut>(BASE, { method: "POST", body: JSON.stringify(agenda) });
  },
  update(id: string, agenda: AgendaIn) {
    return request<AgendaOut>(`${BASE}/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(agenda) });
  },
  remove(id: string) {
    return request<void>(`${BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
  },
  /** Where an address is, to pick a home-visit agenda's origin (admins). */
  locate(address: string, locality: string) {
    return request<LocateResult>(`${BASE}/locate`, { method: "POST", body: JSON.stringify({ address, locality }) });
  },
};

/** What a 409, a 422 with a code or a 503 from this API means, for the admin; null for anything else. */
export function agendaErrorMessage(code: string | null): string | null {
  switch (code) {
    case "duplicate_name":
      return "Ya hay una agenda con ese nombre.";
    case "active_home_visit_exists":
      return "Ya hay una agenda de domicilios activa. Desactivala antes de activar otra.";
    case "has_bookings":
      return "Esta agenda ya tiene reservas: desactivala en lugar de borrarla.";
    case "sede_required":
      return "Elegí la sede de las visitas: el pedido se carga en esa sede.";
    case "unknown_sede":
      return "Esa sede ya no es del laboratorio. Elegí otra.";
    case "georef_unavailable":
      return "No pudimos ubicar la dirección ahora. Probá de nuevo en un rato.";
    default:
      return null;
  }
}

export { WEEKDAY_NAMES };

/** «07:00» from the API's «07:00:00» (or a time input that added seconds). */
export function hhmm(time: string): string {
  return time.slice(0, 5);
}

/** A plain maps link from the coordinates: no API key. */
export function mapsHref(place: Pick<Place, "lat" | "lon">): string {
  return `https://www.google.com/maps?q=${place.lat},${place.lon}`;
}

/** «Lu a Sá», or «Lu, Mi, Vi» when the days are not consecutive. */
function daysText(days: number[]): string {
  const sorted = [...new Set(days)].sort((a, b) => a - b);
  const first = sorted[0];
  const last = sorted.at(-1);
  // Unique and sorted: consecutive exactly when the span equals the count.
  if (first !== undefined && last !== undefined && sorted.length > 2 && last - first === sorted.length - 1)
    return `${WEEKDAYS[first]} a ${WEEKDAYS[last]}`;
  return sorted.map((day) => WEEKDAYS[day]).join(", ");
}

/** The weekly rows in one line: «Lu a Sá · 07:00 · sin límite», groups joined by «; ». */
export function hoursSummary(hours: AgendaHours[]): string {
  if (hours.length === 0) return "Sin horarios";
  const groups = new Map<string, number[]>();
  for (const row of hours) {
    const time = hhmm(row.first) === hhmm(row.last) ? hhmm(row.first) : `${hhmm(row.first)} a ${hhmm(row.last)}`;
    const places = row.places === null ? "sin límite" : row.places === 1 ? "1 lugar" : `${row.places} lugares`;
    const label = `${time} · ${places}`;
    groups.set(label, [...(groups.get(label) ?? []), row.weekday]);
  }
  return [...groups].map(([label, days]) => `${daysText(days)} · ${label}`).join("; ");
}

/** «4,5 km», one decimal at most. */
export function kmText(km: number): string {
  return `${km.toLocaleString("es-AR", { maximumFractionDigits: 1 })} km`;
}

/** «Hasta 4 km $5.000 · hasta 8 km $10.000». */
export function bandsSummary(bands: DistanceBand[]): string {
  if (bands.length === 0) return "Sin tramos: el bot deriva el precio";
  return bands
    .map((band, index) => `${index === 0 ? "Hasta" : "hasta"} ${kmText(band.up_to_km)} ${pesos(band.amount)}`)
    .join(" · ");
}

/** Whole pesos as typed: «25.000», «$25000» and «25000» are 25000; empty or cents («3.000,50») are NaN. */
export function amountOf(text: string): number {
  const trimmed = text.trim();
  if (!/\d/.test(trimmed) || /[.,]\d{1,2}$/.test(trimmed)) return Number.NaN;
  return Number(trimmed.replace(/[^\d]/g, ""));
}

/** Kilometres as typed: «4», «4,5» or «4.5»; anything else is NaN. */
export function kmOf(text: string): number {
  const trimmed = text.trim().replace(",", ".");
  return /^\d+(\.\d+)?$/.test(trimmed) ? Number(trimmed) : Number.NaN;
}

/** A whole number as typed; anything else (or empty) is NaN. */
export function wholeOf(text: string): number {
  const trimmed = text.trim();
  return /^\d+$/.test(trimmed) ? Number(trimmed) : Number.NaN;
}
