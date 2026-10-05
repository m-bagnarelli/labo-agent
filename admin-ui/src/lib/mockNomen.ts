/** The mock LabWin's nomenclator, edited from the panel (staging only, ADR 0069). */

import { request } from "./api";

export type Practice = {
  abrev: string;
  nombre: string;
  codigo: string;
  precio: string;
};

export type PracticeRow = Practice & {
  /** What update/delete address. */
  key: string;
  /** mock: as the mock has it · edited: corrected from the panel · added: not in the mock. */
  source: "mock" | "edited" | "added";
};

export type MockNomen = {
  can_edit: boolean;
  /** The Nomen the bot reads, in order. */
  rows: PracticeRow[];
};

const BASE = "/admin/config/mock-nomen";
const rowPath = (key: string) => `${BASE}/${encodeURIComponent(key)}`;

export const mockNomenApi = {
  /** 404 when this environment's LabWin is not the mock. */
  list(signal?: AbortSignal) {
    return request<MockNomen>(BASE, { signal });
  },
  add(practice: Practice) {
    return request<PracticeRow>(BASE, { method: "POST", body: JSON.stringify(practice) });
  },
  update(key: string, practice: Practice) {
    return request<PracticeRow>(rowPath(key), { method: "PUT", body: JSON.stringify(practice) });
  },
  remove(key: string) {
    return request<void>(rowPath(key), { method: "DELETE" });
  },
};
