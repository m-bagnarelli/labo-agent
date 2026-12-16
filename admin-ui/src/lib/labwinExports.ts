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
};

export type ExportsOut = {
  /** False: the laboratory's numbering is not set up, so no file can be generated. */
  configured: boolean;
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
