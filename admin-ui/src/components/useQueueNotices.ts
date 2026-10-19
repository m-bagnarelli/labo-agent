import { useCallback, useEffect, useRef } from "react";

import { waitingOnMe, wroteAgain } from "../lib/queue";
import type { ConversationOut } from "../lib/types";

/**
 * Browser notifications from the queue: a conversation newly in «Necesita persona», or a patient writing again in
 * one taken by me (ADR 0085). Returns `observe`, fed every refreshed list; the first list only sets the baseline.
 * Permission is asked on the first click or key, as browsers require a gesture.
 */
export function useQueueNotices(myId: string | null): (list: ConversationOut[]) => void {
  const knownHuman = useRef<Set<string>>(new Set());
  // Taken by me and waiting on the patient: id → when their message arrived.
  const knownWaiting = useRef<Map<string, string>>(new Map());
  const ready = useRef(false);
  const pending = useRef<ConversationOut | null>(null);

  // Until the session says who I am, mine look like nobody's: re-baseline when it does, so they do not all ring.
  useEffect(() => {
    ready.current = false;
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
    (list: ConversationOut[]) => {
      const humanIds = list.filter((row) => row.state === "DERIVADO_HUMANO").map((row) => row.id);
      const waiting = waitingOnMe(list, myId);
      if (ready.current) {
        const fresh = humanIds.filter((id) => !knownHuman.current.has(id));
        const notifyId = fresh[0] ?? wroteAgain(waiting, knownWaiting.current)[0];
        if (notifyId) maybeNotify(list.find((row) => row.id === notifyId), pending);
      }
      knownHuman.current = new Set(humanIds);
      knownWaiting.current = waiting;
      ready.current = true;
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
