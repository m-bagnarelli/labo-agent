/** Spanish labels for FSM states — shared by queue chips, filters, and dossier. */

import type { CaseOutcome } from "./types";

export const STATE_LABELS: Record<string, string> = {
  INICIO: "Inicio",
  COLLECTING: "Juntando datos",
  EXTRACTING: "Extrayendo",
  READY: "Confirmando",
  WRITING: "Registrando",
  DONE: "Confirmada",
  DERIVADO_HUMANO: "Derivada",
  CONTROLADO_POR_HUMANO: "Tomada",
  ESPERANDO_PAGO: "Esperando pago",
};

export const STATE_FILTER_OPTIONS = [
  { value: "", label: "Todas" },
  { value: "DERIVADO_HUMANO", label: "Derivadas" },
  { value: "CONTROLADO_POR_HUMANO", label: "Tomadas" },
  { value: "INICIO", label: "Inicio" },
  { value: "COLLECTING", label: "Juntando datos" },
  { value: "EXTRACTING", label: "Extrayendo" },
  { value: "READY", label: "Confirmando" },
  { value: "WRITING", label: "Registrando" },
  { value: "DONE", label: "Confirmadas" },
] as const;

export function stateLabel(state: string): string {
  return STATE_LABELS[state] ?? state.replaceAll("_", " ");
}

const WRITE_STATUS_LABELS: Record<string, string> = {
  success: "Registrada",
  failed: "Alta falló",
  dry_run: "Simulado",
};

export function writeStatusLabel(status: string): string {
  return WRITE_STATUS_LABELS[status] ?? status;
}

export function yesNo(value: boolean): "Sí" | "No" {
  return value ? "Sí" : "No";
}

/** How an operator closed a handed-off case (ADR 0065). */
export const OUTCOME_LABELS: Record<CaseOutcome, string> = {
  loaded_by_hand: "Cargada a mano en LabWin",
  resolved_without_alta: "Resuelto sin alta",
  discarded: "Descartado",
};

export function outcomeLabel(outcome: string): string {
  return OUTCOME_LABELS[outcome as CaseOutcome] ?? outcome;
}
