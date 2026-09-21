import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { createClient } from "../lib/api";
import { persistTheme, readTheme, type Theme } from "../lib/theme";
import {
  ApiError,
  type ConversationDetailOut,
  type ConversationOut,
  type MessageOut,
  type SedeOut,
} from "../lib/types";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { DossierPane } from "./DossierPane";
import { QueuePane } from "./QueuePane";
import { ThemeToggle } from "./ThemeToggle";
import { ThreadPane } from "./ThreadPane";

const LIST_MS = 5_000;
const THREAD_MS = 3_000;
const CONFLICT = "No se puede desde este estado";

function lostSession(err: unknown): boolean {
  return err instanceof ApiError && err.status === 403;
}

type Props = {
  onLeave: () => void;
  onSessionLost: () => void;
};

export function Console({ onLeave, onSessionLost }: Props) {
  const client = useMemo(() => createClient(), []);
  const [theme, setTheme] = useState<Theme>(() => readTheme());
  const [rows, setRows] = useState<ConversationOut[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [stateFilter, setStateFilter] = useState("");
  const [sedeFilter, setSedeFilter] = useState("");
  const [sedes, setSedes] = useState<SedeOut[]>([]);
  const [labDisplayName, setLabDisplayName] = useState("Labo");
  const [detail, setDetail] = useState<ConversationDetailOut | null>(null);
  const [messages, setMessages] = useState<MessageOut[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const knownHuman = useRef<Set<string>>(new Set());
  const notifiedReady = useRef(false);
  const selected = rows.find((row) => row.id === selectedId);

  useEffect(() => {
    if (typeof Notification !== "undefined" && Notification.permission === "default") {
      void Notification.requestPermission();
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const [session, sedeList] = await Promise.all([client.getSession(), client.listSedes()]);
        if (cancelled) return;
        if (session.tenant_display_name) setLabDisplayName(session.tenant_display_name);
        setSedes(sedeList);
      } catch {
        // Header falls back to "Labo"; sede filter stays empty.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [client]);

  const refreshList = useCallback(async () => {
    const list = await client.listConversations({
      state: stateFilter || undefined,
      limit: 50,
    });
    setRows(list);
    const humanIds = list.filter((row) => row.state === "DERIVADO_HUMANO").map((row) => row.id);
    if (!notifiedReady.current) {
      knownHuman.current = new Set(humanIds);
      notifiedReady.current = true;
      return;
    }
    const fresh = humanIds.filter((id) => !knownHuman.current.has(id));
    if (fresh.length > 0) {
      const first = list.find((row) => row.id === fresh[0]);
      maybeNotify(first);
    }
    knownHuman.current = new Set(humanIds);
  }, [client, stateFilter]);

  const refreshThread = useCallback(
    async (id: string) => {
      const [nextDetail, nextMessages] = await Promise.all([
        client.getConversation(id),
        client.getMessages(id),
      ]);
      setDetail(nextDetail);
      setMessages(nextMessages);
    },
    [client],
  );

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      if (document.visibilityState === "hidden") return;
      try {
        await refreshList();
      } catch (err) {
        if (cancelled) return;
        if (lostSession(err)) {
          onSessionLost();
          return;
        }
        setNotice("No pude refrescar la cola.");
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), LIST_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [refreshList, onSessionLost]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setMessages([]);
      return;
    }
    let cancelled = false;
    const tick = async () => {
      if (document.visibilityState === "hidden") return;
      try {
        await refreshThread(selectedId);
      } catch (err) {
        if (cancelled) return;
        if (lostSession(err)) {
          onSessionLost();
          return;
        }
        setNotice("No pude refrescar el hilo.");
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), THREAD_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [selectedId, refreshThread, onSessionLost]);

  useEffect(() => {
    if (rows.length === 0 || selectedId) return;
    const firstHuman = rows.find((row) => row.state === "DERIVADO_HUMANO" && !row.labwin_failed);
    setSelectedId((firstHuman ?? rows[0])?.id ?? null);
  }, [rows, selectedId]);

  const runAction = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setNotice(null);
    try {
      await action();
      if (selectedId) await refreshThread(selectedId);
      await refreshList();
    } catch (err) {
      if (lostSession(err)) {
        onSessionLost();
        return;
      }
      if (err instanceof ApiError && err.status === 409) setNotice(CONFLICT);
      else setNotice(err instanceof Error ? err.message : "No se pudo");
    } finally {
      setBusy(false);
    }
  };

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    persistTheme(next);
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-background text-foreground">
      <header className="flex h-12 shrink-0 items-center justify-between px-4">
        <div className="flex items-center gap-3">
          <p className="font-heading text-lg font-semibold leading-none tracking-tight">{labDisplayName}</p>
          <p className="font-mono text-[10px] font-medium uppercase leading-none tracking-[0.2em] text-muted-foreground">
            Consola
          </p>
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle theme={theme} onToggle={toggleTheme} />
          <Button type="button" variant="ghost" size="sm" onClick={onLeave}>
            Salir
          </Button>
        </div>
      </header>
      <Separator />
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[320px_minmax(0,1fr)_340px]">
        <QueuePane
          rows={rows}
          selectedId={selectedId}
          query={query}
          stateFilter={stateFilter}
          sedeFilter={sedeFilter}
          sedes={sedes}
          onQuery={setQuery}
          onStateFilter={setStateFilter}
          onSedeFilter={setSedeFilter}
          onSelect={(id) => {
            setNotice(null);
            setSelectedId(id);
          }}
        />
        <ThreadPane
          client={client}
          conversation={selected}
          detail={detail}
          messages={messages}
          busy={busy}
          notice={notice}
          onTake={() => void runAction(() => client.takeControl(selectedId!))}
          onReturn={() => void runAction(() => client.returnControl(selectedId!))}
          onSend={async (body) => {
            await runAction(() => client.sendMessage(selectedId!, body));
          }}
        />
        <DossierPane detail={detail} sedes={sedes} />
      </div>
    </div>
  );
}

function maybeNotify(row: ConversationOut | undefined): void {
  if (!row || typeof Notification === "undefined") return;
  if (Notification.permission === "default") {
    void Notification.requestPermission().then((permission) => {
      if (permission === "granted") pushNotify(row);
    });
    return;
  }
  if (Notification.permission === "granted") pushNotify(row);
}

function pushNotify(row: ConversationOut): void {
  const title = row.labwin_failed ? "Hay que cargar un alta a mano" : "Hay que atender a alguien";
  const body = row.patient_name || row.wa_phone;
  new Notification(title, { body, tag: row.id });
}
