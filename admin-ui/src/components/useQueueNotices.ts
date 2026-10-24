import { useCallback, useEffect, useRef } from "react";

import { waitingOnMe, wroteAgain } from "../lib/queue";
import type { ConversationOut, QueueFilter } from "../lib/types";

/**
 * Browser notifications from the queue: a conversation newly in «Necesita persona», or a patient writing again in
 * one taken by me (ADR 0085). Returns `observe`, fed every refreshed list with the «Estado» filter it was fetched
 * with. A list only feeds the baselines it holds entirely, and the first list after a filter change only sets them,
 * so switching filters never rings for what was already there. While filtered away, nothing new rings.
 * Permission is asked on the first click or key, as browsers require a gesture.
 */
export function useQueueNotices(
  myId: string | null,
): (list: ConversationOut[], filter: QueueFilter | null) => void {
  // null: no baseline yet.
  const knownHuman = useRef<Set<string> | null>(null);
  // Prepared for a manual LabWin load, waiting on reception (ADR 0100).
  const knownPreingreso = useRef<Set<string> | null>(null);
  // Taken by me and waiting on the patient: id → when their message arrived.
  const knownWaiting = useRef<Map<string, string> | null>(null);
  const lastFilter = useRef<QueueFilter | null>(null);
  const pending = useRef<ConversationOut | null>(null);

  // Until the session says who I am, mine look like nobody's: re-baseline when it does, so they do not all ring.
  useEffect(() => {
    knownHuman.current = null;
    knownPreingreso.current = null;
    knownWaiting.current = null;
  }, [myId]);

  useEffect(() => {
    const ask = () => {
      requestNotifyPermission(pending);
    };
    window.addEventListener("pointerdown", ask, { once: true });
    window.addEventListener("keydown", ask, { once: true });
    return () => {
      window.removeEventListener("pointerdown", ask);
      window.removeEventListener("keydown", ask);
    };
  }, []);

  return useCallback(
    (list: ConversationOut[], filter: QueueFilter | null) => {
      if (filter !== lastFilter.current) {
        knownHuman.current = null;
        knownPreingreso.current = null;
        knownWaiting.current = null;
        lastFilter.current = filter;
      }
      let notifyId: string | undefined;
      if (filter === null || filter === "human") {
        const humanIds = list.filter((row) => row.state === "DERIVADO_HUMANO").map((row) => row.id);
        const known = knownHuman.current;
        if (known) notifyId = humanIds.find((id) => !known.has(id));
        knownHuman.current = new Set(humanIds);
      }
      // A preingreso is work for reception too: a new one must notify (ADR 0100).
      if (filter === null || filter === "preingreso") {
        const preIds = list.filter((row) => row.state === "PREINGRESO").map((row) => row.id);
        const known = knownPreingreso.current;
        if (known) notifyId ??= preIds.find((id) => !known.has(id));
        knownPreingreso.current = new Set(preIds);
      }
      if (filter === null || filter === "taken") {
        const waiting = waitingOnMe(list, myId);
        if (knownWaiting.current) notifyId ??= wroteAgain(waiting, knownWaiting.current)[0];
        knownWaiting.current = waiting;
      }
      if (notifyId) maybeNotify(list.find((row) => row.id === notifyId), pending);
    },
    [myId],
  );
}

function requestNotifyPermission(pending: { current: ConversationOut | null }): void {
  if (typeof Notification === "undefined") return;
  if (Notification.permission !== "default") return;
  void Notification.requestPermission().then((permission) => {
    const row = pending.current;
    pending.current = null;
    if (permission === "granted" && row) pushNotify(row);
  });
}

function maybeNotify(
  row: ConversationOut | undefined,
  pending: { current: ConversationOut | null },
): void {
  if (!row || typeof Notification === "undefined") return;
  if (Notification.permission === "granted") {
    pushNotify(row);
    return;
  }
  if (Notification.permission === "default") pending.current = row;
}

function pushNotify(row: ConversationOut): void {
  const title =
    row.state === "CONTROLADO_POR_HUMANO"
      ? "Te escribió un paciente"
      : row.labwin_failed
        ? "Hay que cargar un alta a mano"
        : "Hay que atender a alguien";
  const body = row.patient_name || row.wa_phone;
  new Notification(title, { body, tag: row.id });
}
