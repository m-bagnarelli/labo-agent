/** Spanish labels for FSM states — shared by queue rows and the thread badge. */

import type { CaseOutcome, DossierStudyStatus } from "./types";

export const STATE_LABELS: Record<string, string> = {
  INICIO: "Inicio",
  COLLECTING: "Juntando datos",
  EXTRACTING: "Extrayendo",
  READY: "Confirmando",
  WRITING: "Registrando",
  DONE: "Confirmada",
  // Prepared for a manual LabWin load: the laboratory has no API (ADR 0100).
  PREINGRESO: "Para cargar en LabWin",
  DERIVADO_HUMANO: "Derivada",
  CONTROLADO_POR_HUMANO: "Tomada",
  ESPERANDO_PAGO: "Esperando pago",
};

export function stateLabel(state: string): string {
  return STATE_LABELS[state] ?? state.replaceAll("_", " ");
}

const WRITE_STATUS_LABELS: Record<string, string> = {
  success: "Registrada",
  failed: "Alta falló",
  dry_run: "Simulado",
  // Nothing written: the laboratory has no LabWin API (ADR 0100).
  preingreso: "Preingreso, se carga a mano",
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

/** The system's close of a request idle for a day (ADR 0090): never offered in «Finalizar». */
const ABANDONED_LABEL = "Abandonado (24 h sin respuesta)";

export function outcomeLabel(outcome: string): string {
  if (outcome === "abandoned") return ABANDONED_LABEL;
  return OUTCOME_LABELS[outcome as CaseOutcome] ?? outcome;
}

/** How a line of the order ended up (ADR 0080); `resolved` shows its practices instead. */
const STUDY_STATUS_LABELS: Record<DossierStudyStatus, string> = {
  resolved: "Resuelta",
  included: "Ya incluida",
  to_resolve: "A resolver",
  not_in_nomen: "No está en el nomenclador",
  removed: "Quitada",
  administrative: "No es un estudio",
  not_offered: "No lo hace el laboratorio",
  unchecked: "Sin validar todavía",
};

export function studyStatusLabel(status: DossierStudyStatus, live = true): string {
  if (!live && (status === "to_resolve" || status === "not_in_nomen")) return "Pasó a una persona";
  return STUDY_STATUS_LABELS[status] ?? status;
}

/** The order's doctor against LabWin's Medicos; nothing to say when it matched. */
export function doctorStatusLabel(status: string | null): string | null {
  if (status === "not_found")
    return "No está en Medicos: se carga sin número de médico.";
  if (status === "ambiguous") return "Coincide con varios médicos en LabWin.";
  return null;
}
