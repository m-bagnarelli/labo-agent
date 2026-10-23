/** The laboratory's particular price list (ADR 0096, 0097). */

import { request } from "./api";
import type { PracticeRef } from "./practices";
import type { NomenRow } from "./types";

export type PriceRow = {
  /** The study as the laboratory's list writes it: what the bot cites. */
  written: string;
  /** The normalized name: the row's identity. */
  key: string;
  /** One practice, several the list charges together, or none yet. */
  practices: PracticeRef[];
  /** Whole pesos. */
  amount: number;
  /** priced: the bot quotes it; pending: the laboratory has not confirmed its practices. */
  status: "priced" | "pending";
};

export type PriceList = {
  can_edit: boolean;
  /** The list's date (YYYY-MM-DD) and file; null before any list is loaded. */
  valid_from: string | null;
  source: string | null;
  rows: PriceRow[];
};

const PESOS = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 0 });

/** «$16.500», as the bot cites it. */
export function pesos(amount: number): string {
  return `$${PESOS.format(amount)}`;
}

/** The price list's address, optionally searching for one study or abbreviation. */
export function pricesHref(query?: string): string {
  return query ? `#/config/precios?${new URLSearchParams({ q: query })}` : "#/config/precios";
}

const BASE = "/admin/config/prices";

export const pricesApi = {
  list(signal?: AbortSignal) {
    return request<PriceList>(BASE, { signal });
  },
  /** The laboratory's practices matching `q`, to pick a study's practices (admins). */
  searchPractices(q: string) {
    return request<NomenRow[]>(`${BASE}/practices?${new URLSearchParams({ q })}`);
  },
  /** An admin sets a study's price and practices; no practices = «Falta confirmar». */
  update(key: string, amount: number, abrevs: string[]) {
    return request<PriceRow>(`${BASE}/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: JSON.stringify({ amount, abrevs }),
    });
  },
};
