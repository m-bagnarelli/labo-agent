import type { ConversationOut } from "./types";

export type QueueGroupId = "human" | "labwin" | "taken" | "open" | "done";

export type QueueGroup = {
  id: QueueGroupId;
  title: string;
  hint: string;
  rows: ConversationOut[];
};

function waitStamp(row: ConversationOut): number {
  const raw = row.state_changed_at ?? row.created_at ?? row.updated_at;
  const value = new Date(raw).getTime();
  return Number.isNaN(value) ? Number.POSITIVE_INFINITY : value;
}

export function sortByWait(rows: ConversationOut[]): ConversationOut[] {
  return [...rows].sort((a, b) => waitStamp(a) - waitStamp(b));
}

export function groupQueue(rows: ConversationOut[]): QueueGroup[] {
  const human: ConversationOut[] = [];
  const labwin: ConversationOut[] = [];
  const taken: ConversationOut[] = [];
  const done: ConversationOut[] = [];
  const open: ConversationOut[] = [];

  for (const row of rows) {
    if (row.state === "DERIVADO_HUMANO" && row.labwin_failed) labwin.push(row);
    else if (row.state === "DERIVADO_HUMANO") human.push(row);
    else if (row.state === "CONTROLADO_POR_HUMANO") taken.push(row);
    else if (row.state === "DONE") done.push(row);
    else open.push(row);
  }

  const groups: QueueGroup[] = [
    {
      id: "human",
      title: "Necesitan persona",
      hint: "Hablarle al paciente. El flujo se rindió.",
      rows: sortByWait(human),
    },
    {
      id: "labwin",
      title: "Cargar el alta a mano",
      hint: "LabWin falló. No es un chat: es cargar la orden.",
      rows: sortByWait(labwin),
    },
    {
      id: "taken",
      title: "Tomadas",
      hint: "Las contestás vos. El agente no responde hasta que devuelvas el hilo.",
      rows: sortByWait(taken),
    },
    {
      id: "open",
      title: "En curso",
      hint: "Siguen con el flujo.",
      rows: sortByWait(open),
    },
    {
      id: "done",
      title: "Confirmadas",
      hint: "Alta hecha. Quedan en la cola por si vuelve a escribir.",
      rows: sortByWait(done),
    },
  ];
  return groups.filter((group) => group.rows.length > 0);
}

export function matchesQuery(row: ConversationOut, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  const haystack = [row.patient_name, row.wa_phone, row.last_message, row.sede_name, row.state]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return haystack.includes(needle);
}
