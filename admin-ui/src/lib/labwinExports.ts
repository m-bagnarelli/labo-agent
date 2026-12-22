/** The LabWin TXT files (ADR 0109): the confirmed orders waiting for one, generating a sede's file and
 * downloading it. Nothing is sent anywhere: reception imports the file in LabWin. */

import { request } from "./api";

export type ExportSede = { id: string; name: string };

export type ExportFile = {
  id: string;
  sede: string;
  filename: string;
  order_count: number;
  created_by: string;
  created_at: string;
};

export type QueuedOrder = {
  order_id: string;
  conversation_id: string;
  patient: string;
  sede: string;
  queued_at: string;
  /** Why the order would not go in the file now (codes the backend names); empty: it goes in the next one. */
  held_reasons: string[];
  dni: string;
  insurer: string;
  practices: string[];
  review: "pending" | "approved" | "rejected";
  /** Sent back with a decision, so it applies only to what the operator read (ADR 0111). */
  version: number;
  reviewed_by: string | null;
  review_note: string | null;
};

export type Corrections = { full_name?: string; dni?: string; insurer?: string; removed_practices?: string[] };

export type Decision =
  | { action: "approve" }
  | { action: "reject"; note: string }
  | { action: "correct"; corrections: Corrections };

export type ExportsOut = {
  /** False: the laboratory's numbering is not set up, so no file can be generated. */
  configured: boolean;
  /** Only approved orders go in a file. */
  review_required: boolean;
  insurers: string[];
  sedes: ExportSede[];
  queued: QueuedOrder[];
  files: ExportFile[];
};

export type GenerateOut = { file: ExportFile | null; exported: number; held: number };

const BASE = "/admin/labwin-exports";

export const labwinExportsApi = {
  list(signal?: AbortSignal) {
    return request<ExportsOut>(BASE, { signal });
  },
  review(order: QueuedOrder, decision: Decision) {
    return request<{ review: string; version: number }>(`${BASE}/orders/${encodeURIComponent(order.order_id)}/review`, {
      method: "POST",
      body: JSON.stringify({ ...decision, version: order.version }),
    });
  },
  generate(sedeId: string) {
    return request<GenerateOut>(BASE, { method: "POST", body: JSON.stringify({ sede_id: sedeId }) });
  },
};

/** The file itself: the backend answers with a short-lived link that saves it under its name. */
export function downloadHref(file: ExportFile): string {
  return `${BASE}/${encodeURIComponent(file.id)}/download`;
}

const PRACTICE_PREFIX = "practice without LabWin code: ";

/** A held reason in the operator's words. */
export function heldReasonText(reason: string): string {
  if (reason.startsWith(PRACTICE_PREFIX)) return `«${reason.slice(PRACTICE_PREFIX.length)}» no tiene código LabWin`;
  if (reason === "insurer without LabWin code") return "La obra social no tiene código LabWin";
  if (reason === "no practices") return "No tiene prácticas";
  return reason;
}

/** What one generation did, for the notice above the lists. */
export function generatedText(result: GenerateOut): string {
  const held = result.held === 0 ? "" : result.held === 1 ? " 1 orden quedó retenida." : ` ${result.held} órdenes quedaron retenidas.`;
  if (result.exported === 0) return `No había órdenes listas para exportar.${held}`;
  const orders = result.exported === 1 ? "1 orden" : `${result.exported} órdenes`;
  return `Archivo generado con ${orders}.${held}`;
}

/** Where a queued order stands, in the operator's words. */
export function orderStatusText(order: QueuedOrder, reviewRequired: boolean): string {
  if (order.review === "rejected") return `Rechazada: ${order.review_note ?? ""}`;
  if (order.held_reasons.length > 0) return `Retenida: ${order.held_reasons.map(heldReasonText).join(" · ")}`;
  if (!reviewRequired) return "Lista para el próximo archivo";
  if (order.review === "approved") return `Aprobada por ${order.reviewed_by ?? "un operador"}`;
  return order.version > 1 ? "Corregida, falta aprobarla" : "Falta revisarla";
}

/** Why a decision did not apply. */
export function reviewErrorText(detail: string): string {
  if (detail === "changed") return "Otra persona corrigió esta orden. Revisala de nuevo antes de decidir.";
  if (detail === "already_exported") return "La orden ya salió en un archivo.";
  if (detail === "already_rejected") return "La orden ya fue rechazada.";
  if (detail === "held") return "Le falta un código LabWin. Corregila antes de aprobarla.";
  return "No se pudo guardar la decisión.";
}
