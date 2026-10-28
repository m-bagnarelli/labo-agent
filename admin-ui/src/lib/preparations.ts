/** The laboratory's preparation texts (ADR 0108). */

import { request } from "./api";
import type { PracticeRef } from "./practices";
import type { NomenRow } from "./types";

export type PreparationRow = {
  id: string;
  /** As the laboratory names it: «PSA», «Orina de 24 horas». */
  title: string;
  /** What the patient gets, verbatim. */
  body: string;
  /** The practices it applies to; none = pending. */
  practices: PracticeRef[];
  /** sent: closings quote it · pending: no practices yet, never sent. */
  status: "sent" | "pending";
};

export type PreparationList = {
  can_edit: boolean;
  rows: PreparationRow[];
};

export type PreparationInput = { title: string; body: string; abrevs: string[] };

const BASE = "/admin/config/preparations";

export const preparationsApi = {
  list(signal?: AbortSignal) {
    return request<PreparationList>(BASE, { signal });
  },
  /** The laboratory's practices matching `q` (same catalog search as prices). */
  searchPractices(q: string) {
    return request<NomenRow[]>(`/admin/config/prices/practices?${new URLSearchParams({ q })}`);
  },
  create(input: PreparationInput) {
    return request<PreparationRow>(BASE, { method: "POST", body: JSON.stringify(input) });
  },
  update(id: string, input: PreparationInput) {
    return request<PreparationRow>(`${BASE}/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(input),
    });
  },
  remove(id: string) {
    return request<void>(`${BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
  },
};
