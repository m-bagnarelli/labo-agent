/** The laboratory's practice catalog: LabWin's nomenclator export, kept per lab (ADR 0071). */

import { request } from "./api";
import type { NomenRow } from "./types";

export type Practice = {
  /** As LabWin writes it: case tells APB from APb. */
  abrev: string;
  nombre: string;
  /** Weekdays the practice is done, 0 = Monday … 6 = Sunday. */
  realization_days: number[];
  /** Working days until the result; 0 = not known. */
  turnaround_days: number;
  /** The laboratory does not do it (ADR 0103): the bot says so and never loads it. Kept across imports. */
  not_done: boolean;
};

export type Catalog = {
  can_edit: boolean;
  rows: Practice[];
};

export type PracticeRef = { abrev: string; nombre: string };

export type CatalogPreview = {
  /** Sent back unchanged to apply. */
  entries: Practice[];
  header_row: number;
  rows: number;
  /** Rows left out for a «NO USAR» section. */
  retired: number;
  issues: { row: number; name: string; message: string }[];
  added: PracticeRef[];
  changed: PracticeRef[];
  removed: PracticeRef[];
  unchanged: number;
};

export type PracticeAlias = {
  id: string;
  /** The study as the order or the patient wrote it. */
  written: string;
  /** One practice, or several for a study LabWin loads as several (ADR 0079). */
  practices: PracticeRef[];
  /** Only when the same order also asks for one of these (ADR 0091); null: always. */
  requires_any: PracticeRef[] | null;
  operator: string | null;
  created_at: string;
};

export type AliasList = { can_edit: boolean; rows: PracticeAlias[] };

export type CatalogApplied = { added: number; changed: number; removed: number; total: number };

/** LabWin's weekday codes, Monday first. */
export const WEEKDAYS = ["Lu", "Ma", "Mi", "Ju", "Vi", "Sa", "Do"] as const;
export const WEEKDAY_NAMES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"] as const;

export function daysText(days: number[]): string {
  return days.map((day) => WEEKDAYS[day]).join(" ");
}

const BASE = "/admin/config/practices";
const rowPath = (abrev: string) => `${BASE}/${encodeURIComponent(abrev)}`;

export const practicesApi = {
  list(signal?: AbortSignal) {
    return request<Catalog>(BASE, { signal });
  },
  add(practice: Practice) {
    return request<Practice>(BASE, { method: "POST", body: JSON.stringify(practice) });
  },
  update(abrev: string, practice: Practice) {
    return request<Practice>(rowPath(abrev), { method: "PUT", body: JSON.stringify(practice) });
  },
  remove(abrev: string) {
    return request<void>(rowPath(abrev), { method: "DELETE" });
  },
  previewFile(file: File, format: "xlsx" | "csv") {
    return request<CatalogPreview>(`${BASE}/import/preview?${new URLSearchParams({ format })}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": "application/octet-stream" },
    });
  },
  applyImport(preview: CatalogPreview) {
    return request<CatalogApplied>(`${BASE}/import/apply`, {
      method: "POST",
      body: JSON.stringify({ entries: preview.entries }),
    });
  },
};

const ALIASES = "/admin/config/practice-aliases";

/** Studies remembered for good: «Usar siempre esta» in the dossier (ADR 0073) or added here (ADR 0079). */
export const aliasesApi = {
  list(signal?: AbortSignal) {
    return request<AliasList>(ALIASES, { signal });
  },
  searchNomen(q: string) {
    return request<NomenRow[]>(`${ALIASES}/nomen?${new URLSearchParams({ q })}`);
  },
  /** Adds the study, or replaces what it was remembered as (condition included). */
  add(written: string, abrevs: string[], requiresAny: string[] = []) {
    const requires_any = requiresAny.length > 0 ? requiresAny : null;
    return request<void>(ALIASES, { method: "POST", body: JSON.stringify({ written, abrevs, requires_any }) });
  },
  remove(id: string) {
    return request<void>(`${ALIASES}/${encodeURIComponent(id)}`, { method: "DELETE" });
  },
};
