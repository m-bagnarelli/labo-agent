/** Laboratory configuration: the insurer coverage list (ADR 0067). */

import { request } from "./api";

/** `missing`: no code, so the LabWin TXT holds its orders (ADR 0109); `not_needed`: no code and none is needed. */
export type LabwinStatus = "ok" | "missing" | "not_needed" | "unknown_code" | "unverified";

/** What the patient pays per order on top of the studies (ADR 0106). */
export type OrderCharge = { concept: string; amount: number };

export type CoverageEntry = {
  name: string;
  acronym: string;
  conditions_text: string;
  requires_authorization: boolean;
  order_validity_days: number | null;
  accepts_photo_order: boolean;
  labwin_code: string;
  mutual_code: string;
  order_charges: OrderCharge[];
  /** Said to the patient as written, when the insurer is confirmed and at the closing. */
  patient_notice: string;
};

export type CoverageEntryOut = CoverageEntry & {
  /** normalize(name): the row's identity in URLs. */
  key: string;
  labwin_status: LabwinStatus;
};

export type CoverageList = {
  /** null: never imported — the bot has no coverage (asks or hands off). */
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
  reordered: boolean;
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
  reordered: boolean;
};

export type RevisionDetail = Revision & { entries: CoverageEntryOut[] };

export type MatchResult = {
  result: "unique" | "several" | "too_many" | "none" | "unavailable";
  entries: string[];
};

export type ImportMode = "replace" | "merge";

export type FieldChange = { name: string; field: string; label: string; before: string; after: string };

export type ImportPreview = {
  base_revision: number | null;
  mode: ImportMode;
  source: "upload" | "sheet";
  entries: CoverageEntry[];
  present_fields: string[];
  file: {
    source: string;
    sheet_name: string | null;
    header_row: number;
    rows: number;
    columns_missing: string[];
  };
  issues: { row: number; name: string; message: string }[];
  added: string[];
  changed: FieldChange[];
  removed: string[];
  unchanged: number;
  reordered: boolean;
  findings: Finding[];
  confirm_removals_required: number | null;
};

export type ImportInfo = { service_account_email: string | null; max_upload_bytes: number };

/** Column names as the panel shows them (the fields a file may lack). */
export const FIELD_NAMES: Record<string, string> = {
  mutual_code: "Código Mutual",
  labwin_code: "Código LabWin",
  name: "Nombre",
  acronym: "Sigla",
  conditions_text: "Condiciones de atención",
  requires_authorization: "Requiere autorización",
  order_validity_days: "Vencimiento de la orden (días)",
  accepts_photo_order: "Acepta la orden por foto",
  patient_notice: "Aviso al paciente",
  order_charges: "Cargos por pedido",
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
  mutual_code: "",
  order_charges: [],
  patient_notice: "",
};

/** Rows per page offered by the coverage table. */
export const PAGE_SIZES = [25, 50, 100] as const;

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
  importInfo(signal?: AbortSignal) {
    return request<ImportInfo>(`${BASE}/import/info`, { signal });
  },
  /** The file goes as the raw body; its extension picks the parser. */
  previewFile(file: File, format: "xlsx" | "csv", mode: ImportMode) {
    return request<ImportPreview>(`${BASE}/import/preview?${new URLSearchParams({ format, mode })}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": "application/octet-stream" },
    });
  },
  previewSheet(url: string, mode: ImportMode) {
    return request<ImportPreview>(`${BASE}/import/preview-sheet?${new URLSearchParams({ mode })}`, {
      method: "POST",
      body: JSON.stringify({ url }),
    });
  },
  applyImport(preview: ImportPreview, confirmRemovals: number | null) {
    return request<WriteResult>(`${BASE}/import/apply`, {
      method: "POST",
      body: JSON.stringify({
        base_revision: preview.base_revision,
        mode: preview.mode,
        source: preview.source,
        entries: preview.entries,
        present_fields: preview.present_fields,
        confirm_removals: confirmRemovals,
      }),
    });
  },
};

/** "xlsx" | "csv" from a file name, or null when it is neither. */
export function fileFormat(name: string): "xlsx" | "csv" | null {
  const lower = name.toLowerCase();
  if (lower.endsWith(".xlsx")) return "xlsx";
  if (lower.endsWith(".csv")) return "csv";
  return null;
}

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
