/** Laboratory configuration: the insurer coverage list (ADR 0067). */

import { request } from "./api";

export type LabwinStatus = "ok" | "missing" | "unknown_code" | "unverified";

export type CoverageEntry = {
  name: string;
  acronym: string;
  conditions_text: string;
  requires_authorization: boolean;
  order_validity_days: number | null;
  accepts_photo_order: boolean;
  labwin_code: string;
};

export type CoverageEntryOut = CoverageEntry & {
  /** normalize(name): the row's identity in URLs. */
  key: string;
  labwin_status: LabwinStatus;
};

export type CoverageList = {
  /** null: never imported — the bot still reads the Google Sheet. */
  revision: number | null;
  can_edit: boolean;
  labwin_checked: boolean;
  entries: CoverageEntryOut[];
};

export type Finding = {
  level: "error" | "warning";
  code: string;
  name: string;
  message: string;
};

export type WriteResult = {
  /** null on a dry run: nothing was saved. */
  revision: number | null;
  added: string[];
  changed: string[];
  removed: string[];
  findings: Finding[];
  confirm_removals_required: number | null;
};

export type RevisionSource = "manual" | "upload" | "sheet" | "migration" | "rollback";

export type Revision = {
  id: number;
  created_at: string;
  source: RevisionSource;
  operator: string | null;
  added: string[];
  changed: string[];
  removed: string[];
};

export type RevisionDetail = Revision & { entries: CoverageEntryOut[] };

export type MatchResult = {
  result: "unique" | "several" | "none" | "unavailable";
  entries: string[];
};

export const SOURCE_LABELS: Record<RevisionSource, string> = {
  manual: "Edición",
  upload: "Excel / CSV",
  sheet: "Google Sheet",
  migration: "Migración",
  rollback: "Restauración",
};

export const EMPTY_ENTRY: CoverageEntry = {
  name: "",
  acronym: "",
  conditions_text: "",
  requires_authorization: false,
  order_validity_days: null,
  accepts_photo_order: true,
  labwin_code: "",
};

const BASE = "/admin/config/coverage";

function dry(dryRun: boolean): string {
  return dryRun ? "?dry_run=true" : "";
}

export const coverageApi = {
  list(signal?: AbortSignal) {
    return request<CoverageList>(BASE, { signal });
  },
  create(entry: CoverageEntry, baseRevision: number | null, dryRun = false) {
    return request<WriteResult>(`${BASE}/entries${dry(dryRun)}`, {
      method: "POST",
      body: JSON.stringify({ base_revision: baseRevision, entry }),
    });
  },
  update(key: string, entry: CoverageEntry, baseRevision: number | null, dryRun = false) {
    return request<WriteResult>(`${BASE}/entries/${encodeURIComponent(key)}${dry(dryRun)}`, {
      method: "PUT",
      body: JSON.stringify({ base_revision: baseRevision, entry }),
    });
  },
  remove(key: string, baseRevision: number | null, dryRun = false) {
    const query = new URLSearchParams();
    if (baseRevision !== null) query.set("base_revision", String(baseRevision));
    if (dryRun) query.set("dry_run", "true");
    return request<WriteResult>(`${BASE}/entries/${encodeURIComponent(key)}?${query}`, {
      method: "DELETE",
    });
  },
  revisions(signal?: AbortSignal) {
    return request<Revision[]>(`${BASE}/revisions`, { signal });
  },
  revision(id: number, signal?: AbortSignal) {
    return request<RevisionDetail>(`${BASE}/revisions/${id}`, { signal });
  },
  restore(id: number, baseRevision: number, confirmRemovals: number | null, dryRun = false) {
    return request<WriteResult>(`${BASE}/revisions/${id}/restore${dry(dryRun)}`, {
      method: "POST",
      body: JSON.stringify({ base_revision: baseRevision, confirm_removals: confirmRemovals }),
    });
  },
  match(query: string, signal?: AbortSignal) {
    return request<MatchResult>(`${BASE}/match?${new URLSearchParams({ q: query })}`, { signal });
  },
  exportUrl: `${BASE}/export.xlsx`,
};

/** A finding as one line, naming the insurer when the message does not. */
export function findingText(finding: Finding): string {
  if (!finding.name || finding.message.includes(finding.name)) return finding.message;
  return `${finding.name}: ${finding.message}`;
}

/** Panel copy for a refused write, or null when it is not one of ours. */
export function writeErrorMessage(code: string | null, data: Record<string, unknown> | null): string | null {
  switch (code) {
    case "revision_conflict":
      return "Alguien cambió la lista mientras editabas. Recargué los datos: revisá y volvé a guardar.";
    case "duplicate_name":
      return "Ya hay una obra social con ese nombre (sin contar tildes ni mayúsculas).";
    case "empty_list":
      return "La lista no puede quedar vacía: el bot no podría responder cobertura.";
    case "not_imported":
      return "Primero hay que importar la lista; hasta entonces el bot lee la planilla de Google.";
    case "confirm_removals":
      return `Este cambio borra ${String(data?.count ?? "muchas")} obras sociales: confirmá el número.`;
    default:
      return null;
  }
}
