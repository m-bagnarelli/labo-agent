/** Practices added to the mock LabWin's nomenclator (staging only, ADR 0069). */

import { request } from "./api";

export type Practice = {
  abrev: string;
  nombre: string;
  codigo: string;
  precio: string;
};

export type AddedPractice = Practice & {
  id: string;
  operator: string | null;
  created_at: string;
};

export type MockNomen = {
  can_edit: boolean;
  /** Added from the panel, oldest first. */
  added: AddedPractice[];
  /** What the mock LabWin itself answers. */
  nomen: Practice[];
};

const BASE = "/admin/config/mock-nomen";

export const mockNomenApi = {
  /** 404 when this environment's LabWin is not the mock. */
  list(signal?: AbortSignal) {
    return request<MockNomen>(BASE, { signal });
  },
  add(practice: Practice) {
    return request<AddedPractice>(BASE, { method: "POST", body: JSON.stringify(practice) });
  },
  remove(id: string) {
    return request<void>(`${BASE}/${id}`, { method: "DELETE" });
  },
};
