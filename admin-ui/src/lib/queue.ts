import type { ConversationOut, QueueFilter } from "./types";

export type QueueGroupId = "human" | "preingreso" | "labwin" | "mine" | "others" | "open" | "closed";

export type QueueGroup = {
  id: QueueGroupId;
  title: string;
  hint: string;
  rows: ConversationOut[];
};

const HUMAN_TITLE = "Necesitan persona";
const PREINGRESO_TITLE = "Para cargar en LabWin";
const OPEN_TITLE = "En curso";
const CLOSED_TITLE = "Cerradas";

/** «Estado» options: the queue's groups, by what a person does — not the FSM step (seconds-long steps filtered to nothing). */
export const QUEUE_FILTER_OPTIONS: { value: QueueFilter; label: string }[] = [
  { value: "preingreso", label: PREINGRESO_TITLE },
  { value: "human", label: HUMAN_TITLE },
  { value: "taken", label: "Tomadas" },
  { value: "open", label: OPEN_TITLE },
  { value: "closed", label: CLOSED_TITLE },
];

function waitStamp(row: ConversationOut): number {
  const raw = row.state_changed_at ?? row.created_at ?? row.updated_at;
  const value = new Date(raw).getTime();
  return Number.isNaN(value) ? Number.POSITIVE_INFINITY : value;
}

export function sortByWait(rows: ConversationOut[]): ConversationOut[] {
  return [...rows].sort((a, b) => waitStamp(a) - waitStamp(b));
}

/** The latest closes on top: an older one is history. */
function newestClosedFirst(rows: ConversationOut[]): ConversationOut[] {
  return [...rows].sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? ""));
}

/** `myId`: the logged-in operator, to split taken conversations into theirs and others' (ADR 0085). */
export function groupQueue(rows: ConversationOut[], myId: string | null): QueueGroup[] {
  const human: ConversationOut[] = [];
  const preingreso: ConversationOut[] = [];
  const labwin: ConversationOut[] = [];
  const mine: ConversationOut[] = [];
  const others: ConversationOut[] = [];
  const closed: ConversationOut[] = [];
  const open: ConversationOut[] = [];

  for (const row of rows) {
    // Nothing was written: the laboratory has no API and reception loads it (ADR 0100).
    if (row.state === "PREINGRESO") preingreso.push(row);
    else if (row.state === "DERIVADO_HUMANO" && row.labwin_failed) labwin.push(row);
    else if (row.state === "DERIVADO_HUMANO") human.push(row);
    else if (row.state === "CONTROLADO_POR_HUMANO" && myId && row.controlled_by?.id === myId) mine.push(row);
    else if (row.state === "CONTROLADO_POR_HUMANO") others.push(row);
    // An alta, or «Finalizar» back to general chat, until the patient writes again.
    else if (row.closed_at) closed.push(row);
    else open.push(row);
  }

  const groups: QueueGroup[] = [
    {
      id: "preingreso",
      title: PREINGRESO_TITLE,
      hint: "El laboratorio no tiene la API: recepción carga la orden a mano y pone el protocolo.",
      rows: sortByWait(preingreso),
    },
    {
      id: "human",
      title: HUMAN_TITLE,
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
      id: "mine",
      title: "Tomadas por vos",
      hint: "Las contestás vos. El agente no responde hasta que devuelvas el hilo.",
      rows: sortByWait(mine),
    },
    {
      id: "others",
      title: "Tomadas por otros",
      hint: "Las está atendiendo otra persona del laboratorio.",
      rows: sortByWait(others),
    },
    {
      id: "open",
      title: OPEN_TITLE,
      hint: "Siguen con el flujo.",
      rows: sortByWait(open),
    },
    {
      id: "closed",
      title: CLOSED_TITLE,
      hint: "Con alta o finalizadas. Si el paciente vuelve a escribir, pasan a «En curso».",
      rows: newestClosedFirst(closed),
    },
  ];
  return groups.filter((group) => group.rows.length > 0);
}

/** Taken by `myId` with the patient waiting: id → when their unanswered message arrived (ADR 0085). */
export function waitingOnMe(rows: ConversationOut[], myId: string | null): Map<string, string> {
  const waiting = new Map<string, string>();
  if (!myId) return waiting;
  for (const row of rows) {
    if (row.state === "CONTROLADO_POR_HUMANO" && row.controlled_by?.id === myId && row.awaiting_reply_since) {
      waiting.set(row.id, row.awaiting_reply_since);
    }
  }
  return waiting;
}

/** Conversations whose patient wrote again since `before`: new or newer unanswered messages. */
export function wroteAgain(now: Map<string, string>, before: Map<string, string>): string[] {
  return [...now].filter(([id, since]) => before.get(id) !== since).map(([id]) => id);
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
