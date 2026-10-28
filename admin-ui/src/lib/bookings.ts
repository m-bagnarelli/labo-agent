/** The laboratory's bookings, by day, for the front desk (ADR 0107): what the extraccionista needs to plan the
 * route, and an operator cancelling or moving one. Neither action messages the patient. */

import { request } from "./api";
import type { Place } from "./agendas";
import { pesos } from "./prices";

export type HomeVisitDetails = {
  /** Where the patient lives; `exact` false = Georef did not find the street, the point is the locality's centre. */
  place: Place | null;
  floor_apartment: string;
  directions: string;
  km: number | null;
  /** Whole pesos; null when the price could not be computed. */
  amount: number | null;
  /** A patient of an insurer that pays nothing. */
  exempt: boolean;
  map_url: string | null;
};

export type BookingOut = {
  id: string;
  agenda_id: string;
  agenda_name: string;
  conversation_id: string | null;
  request_id: string;
  wa_phone: string | null;
  /** ISO with Argentina's offset. */
  starts_at: string;
  ends_at: string;
  status: string;
  home_visit: HomeVisitDetails | null;
};

/** A free slot of the booking's agenda; `places_left` null = no limit. */
export type FreeSlot = { starts_at: string; ends_at: string; places_left: number | null };

const BASE = "/admin/bookings";

export const bookingsApi = {
  /** One day's bookings (`YYYY-MM-DD`, Argentina's date), soonest first. */
  list(day: string, signal?: AbortSignal) {
    return request<BookingOut[]>(`${BASE}?${new URLSearchParams({ day })}`, { signal });
  },
  slots(id: string, signal?: AbortSignal) {
    return request<FreeSlot[]>(`${BASE}/${encodeURIComponent(id)}/slots`, { signal });
  },
  /** `startsAt` exactly as `slots` returned it. 409 `slot_taken`: the slot is no longer free. */
  move(id: string, startsAt: string) {
    return request<BookingOut>(`${BASE}/${encodeURIComponent(id)}/move`, {
      method: "POST",
      body: JSON.stringify({ starts_at: startsAt }),
    });
  },
  cancel(id: string) {
    return request<void>(`${BASE}/${encodeURIComponent(id)}/cancel`, { method: "POST" });
  },
};

/** What a move's 409 means for the operator; null for anything else. */
export function bookingErrorMessage(code: string | null): string | null {
  return code === "slot_taken" ? "Ese turno ya no está libre. Elegí otro." : null;
}

// Bookings are Argentina's wall clock whatever the browser's zone (S9: Argentina only, no DST).
const ARGENTINA = "America/Argentina/Buenos_Aires";

const DAY_PARTS = new Intl.DateTimeFormat("en-CA", {
  timeZone: ARGENTINA,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});
const TIME = new Intl.DateTimeFormat("es-AR", {
  timeZone: ARGENTINA,
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const SHORT_WEEKDAY = new Intl.DateTimeFormat("es-AR", { timeZone: ARGENTINA, weekday: "short" });
const DAY_MONTH = new Intl.DateTimeFormat("es-AR", { timeZone: ARGENTINA, day: "numeric", month: "numeric" });
// A calendar day (`YYYY-MM-DD`) read at UTC noon: the same day in any zone.
const LONG_DAY = new Intl.DateTimeFormat("es-AR", {
  timeZone: "UTC",
  weekday: "long",
  day: "numeric",
  month: "long",
});

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** A real calendar day as `YYYY-MM-DD`. */
export function isDay(text: string): boolean {
  if (!DAY.test(text)) return false;
  const date = new Date(`${text}T12:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === text;
}

/** Argentina's date of an instant, `YYYY-MM-DD`. */
export function argentinaDay(instant: string | number | Date): string {
  const parts = DAY_PARTS.formatToParts(new Date(instant));
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

export function todayInArgentina(): string {
  return argentinaDay(Date.now());
}

/** `day` moved by `days` calendar days. */
export function shiftDay(day: string, days: number): string {
  const date = new Date(`${day}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** «martes, 4 de noviembre». */
export function longDay(day: string): string {
  return LONG_DAY.format(new Date(`${day}T12:00:00Z`));
}

/** «07:00 a 12:00». */
export function timeRange(startsAt: string, endsAt: string): string {
  return `${TIME.format(new Date(startsAt))} a ${TIME.format(new Date(endsAt))}`;
}

/** «mar 4/11 · 07:00 a 12:00». */
export function slotLabel(startsAt: string, endsAt: string): string {
  const start = new Date(startsAt);
  const weekday = SHORT_WEEKDAY.format(start).replace(/\.$/, "");
  return `${weekday} ${DAY_MONTH.format(start)} · ${timeRange(startsAt, endsAt)}`;
}

/** The same instant, whatever the offset each side wrote. */
export function sameInstant(a: string, b: string): boolean {
  return Date.parse(a) === Date.parse(b);
}

/** The bookings view on a day: `#/reservas?dia=2026-11-04`. */
export function bookingsHref(day?: string): string {
  return day ? `#/reservas?${new URLSearchParams({ dia: day })}` : "#/reservas";
}

/** The day in `#/reservas?dia=…`, or null when absent or not a day. */
export function dayFromHash(): string | null {
  const [, search = ""] = window.location.hash.split("?");
  const day = new URLSearchParams(search).get("dia") ?? "";
  return isDay(day) ? day : null;
}

/** «sin cargo» for an exempt patient, «—» when there is no price, else «$10.000». */
export function priceText(home: HomeVisitDetails): string {
  if (home.exempt) return "sin cargo";
  return home.amount === null ? "—" : pesos(home.amount);
}

/** The address as the extraccionista reads it: Georef's when found, else what the patient wrote and the locality. */
export function addressText(place: Place): string {
  return place.exact ? place.normalized : [place.written, place.locality].filter(Boolean).join(", ");
}

/** «ubicación aproximada: centro de Bernal» when Georef did not find the street; null when exact. */
export function approximateNote(place: Place): string | null {
  return place.exact ? null : `ubicación aproximada: centro de ${place.locality}`;
}
