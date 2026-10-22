/** How the dossier words what the patient asked about (ADR 0080 amendment). */

import type { Inquiry } from "./types";

// The tool's weekday codes are unaccented.
const WEEKDAY_LABELS: Record<string, string> = {
  lunes: "lunes",
  martes: "martes",
  miercoles: "miércoles",
  jueves: "jueves",
  viernes: "viernes",
  sabado: "sábado",
  domingo: "domingo",
};

export type InquiryTone = "ok" | "no" | "neutral";

/** The question in a line, and the answer as a short chip when there is one. */
export type InquiryLine = { text: string; answer: string | null; tone: InquiryTone };

function list(names: string[] | undefined): string {
  return (names ?? []).join(", ");
}

export function inquiryLine(item: Inquiry): InquiryLine {
  switch (item.kind) {
    case "hours": {
      const where = item.sedes?.length ? list(item.sedes) : "las sedes";
      const day = item.weekday ? ` el ${WEEKDAY_LABELS[item.weekday] ?? item.weekday}` : "";
      if (item.practices?.length) {
        return { text: `Cuándo hacerse ${list(item.practices)}${day}`, answer: null, tone: "neutral" };
      }
      return { text: `Horarios de ${where}${day}`, answer: null, tone: "neutral" };
    }
    case "study":
      return {
        text: `Si hacemos ${item.practice ?? "un estudio"}`,
        answer: item.practice_known ? "Sí" : item.practice_known === false ? "No lo encontramos" : null,
        tone: item.practice_known ? "ok" : item.practice_known === false ? "no" : "neutral",
      };
    case "coverage": {
      const insurer = item.insurer ?? "una cobertura";
      if (item.practice && item.accepted) {
        const answer =
          item.practice_known === false
            ? "Estudio no encontrado"
            : item.verdict === "covered"
              ? "Cubre"
              : item.verdict === "conditioned"
                ? "Con condiciones"
                : "Sin dato";
        return {
          text: `${item.practice} con ${insurer}`,
          answer,
          tone: item.verdict === "covered" ? "ok" : item.practice_known === false ? "no" : "neutral",
        };
      }
      return {
        text: `Si trabajamos con ${insurer}`,
        answer: item.accepted ? "Sí" : item.accepted === false ? "No figura" : "Varias posibles",
        tone: item.accepted ? "ok" : item.accepted === false ? "no" : "neutral",
      };
    }
    case "price": {
      const priced = item.priced?.length ?? 0;
      const asked = item.practices?.length ?? 0;
      return {
        text: `Precio particular de ${list(item.practices) || "un estudio"}`,
        answer: priced === 0 ? "Al mostrador" : priced >= asked ? "Se lo dimos" : "Algunos",
        tone: priced === 0 ? "neutral" : "ok",
      };
    }
    case "hand_off":
      return { text: item.reason ? `Derivada: ${item.reason}` : "Derivada a una persona", answer: null, tone: "neutral" };
  }
}
