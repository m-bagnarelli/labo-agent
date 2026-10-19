import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import { createClient, isAbortError, setPortalTitle } from "../lib/api";
import { persistTheme, readTheme, type Theme } from "../lib/theme";
import {
  ApiError,
  type ConversationDetailOut,
  type ConversationOut,
  type MessageOut,
  type ResolveOut,
  type SedeOut,
} from "../lib/types";
import { SettingsIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { AccountMenu } from "./AccountMenu";
import { CoverageConfig } from "./CoverageConfig";
import { DossierPane } from "./DossierPane";
import { OperatorsConfig } from "./OperatorsConfig";
import { PracticeAliases } from "./PracticeAliases";
import { PracticesConfig } from "./PracticesConfig";
import { Profile } from "./Profile";
import { QueuePane } from "./QueuePane";
import { SettingsLayout, type SettingsView } from "./SettingsLayout";
import { ThemeToggle } from "./ThemeToggle";
import { ThreadPane } from "./ThreadPane";

type View = "inbox" | SettingsView;

function viewFromHash(): View {
  const hash = window.location.hash;
  if (hash.startsWith("#/perfil")) return "profile";
  if (hash.startsWith("#/config/practicas")) return "practices";
  if (hash.startsWith("#/config/usuarios")) return "operators";
  // «nombres» was the page's address before it was called Sinónimos.
  if (hash.startsWith("#/config/sinonimos") || hash.startsWith("#/config/nombres")) return "aliases";
  return hash.startsWith("#/config") ? "coverage" : "inbox";
}

// A Slack report links here (ADR 0086): `#/conversaciones/<id>` opens that conversation.
const CONVERSATION_LINK = /^#\/conversaciones\/([0-9a-f-]{36})$/i;

function conversationFromHash(): string | null {
  return CONVERSATION_LINK.exec(window.location.hash)?.[1] ?? null;
}

/** The thread header from the dossier, for a linked conversation outside the queue's page. */
function fromDetail(detail: ConversationDetailOut): ConversationOut {
  return {
    id: detail.id,
    wa_phone: detail.wa_phone,
    state: detail.state,
    updated_at: detail.updated_at,
    last_message: null,
    last_message_at: null,
    sede_name: detail.sede_name,
    created_at: detail.created_at,
    state_changed_at: detail.state_changed_at,
    patient_name: null,
    labwin_failed: detail.labwin_error !== null,
    controlled_by: detail.controlled_by ?? null,
  };
}

function subscribeHash(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

const LIST_MS = 5_000;
const THREAD_MS = 3_000;
const CONFLICT = "No se puede desde este estado";
const RESUMED_NOW = "El bot retomó la conversación con esas prácticas.";
const RESUMED_LATER =
  "Pasaron más de 24 horas desde el último mensaje del paciente: el bot retoma cuando vuelva a escribir.";

function lostSession(err: unknown): boolean {
  return err instanceof ApiError && err.status === 403;
}

type Props = {
  onLeave: () => void;
  onSessionLost: () => void;
};

export function Console({ onLeave, onSessionLost }: Props) {
  const client = useMemo(() => createClient(), []);
  const view = useSyncExternalStore(subscribeHash, viewFromHash);
  const [theme, setTheme] = useState<Theme>(() => readTheme());
  const [rows, setRows] = useState<ConversationOut[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(() => conversationFromHash());
  const [query, setQuery] = useState("");
  const [stateFilter, setStateFilter] = useState("");
  const [sedeFilter, setSedeFilter] = useState("");
  const [sedes, setSedes] = useState<SedeOut[]>([]);
  const [labDisplayName, setLabDisplayName] = useState("Labo");
  // The operator's own name for the account menu (ADR 0085); empty for the bearer.
  const [displayName, setDisplayName] = useState("");
  // Only an admin sees «Usuarios» (ADR 0085); the server enforces it too.
  const [isAdmin, setIsAdmin] = useState(false);
  // Who «Tomada por vos» is (ADR 0085); null for the bearer.
  const [myId, setMyId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ConversationDetailOut | null>(null);
  const [messages, setMessages] = useState<MessageOut[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  // What happens after the operator resolved practices (ADR 0073), on the dossier.
  const [resolvedNotice, setResolvedNotice] = useState<string | null>(null);
  const knownHuman = useRef<Set<string>>(new Set());
  const notifiedReady = useRef(false);
  const selectedIdRef = useRef<string | null>(selectedId);
  const pendingNotify = useRef<ConversationOut | null>(null);
  const selected =
    rows.find((row) => row.id === selectedId) ??
    (detail !== null && detail.id === selectedId ? fromDetail(detail) : undefined);

  useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  useEffect(() => {
    const openLinked = () => {
      const id = conversationFromHash();
      if (id === null) return;
      setNotice(null);
      setResolvedNotice(null);
      setSelectedId(id);
      // The link did its job: a reload must not pin this conversation.
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    };
    openLinked();
    window.addEventListener("hashchange", openLinked);
    return () => window.removeEventListener("hashchange", openLinked);
  }, []);


  useEffect(() => {
    const ask = () => {
      void requestNotifyPermission(pendingNotify);
    };
    window.addEventListener("pointerdown", ask, { once: true });
    window.addEventListener("keydown", ask, { once: true });
    return () => {
      window.removeEventListener("pointerdown", ask);
      window.removeEventListener("keydown", ask);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const [session, sedeList] = await Promise.all([client.getSession(), client.listSedes()]);
        if (cancelled) return;
        if (session.tenant_display_name) setLabDisplayName(session.tenant_display_name);
        setDisplayName(session.display_name ?? session.username ?? "");
        setIsAdmin(session.role === "admin");
        setMyId(session.operator_id);
        setPortalTitle(session.tenant_display_name);
        setSedes(sedeList);
      } catch {
        // Header falls back to "Labo"; sede filter stays empty.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [client]);

  const refreshList = useCallback(
    async (signal?: AbortSignal) => {
      const list = await client.listConversations({
        state: stateFilter || undefined,
        limit: 50,
        signal,
      });
      if (signal?.aborted) return;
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
        maybeNotify(first, pendingNotify);
      }
      knownHuman.current = new Set(humanIds);
    },
    [client, stateFilter],
  );

  const refreshThread = useCallback(
    async (id: string, signal?: AbortSignal) => {
      const [nextDetail, nextMessages] = await Promise.all([
        client.getConversation(id, signal),
        client.getMessages(id, signal),
      ]);
      if (signal?.aborted || selectedIdRef.current !== id) return;
      setDetail(nextDetail);
      setMessages(nextMessages);
    },
    [client],
  );

  useEffect(() => {
    const controller = new AbortController();
    const tick = () => {
      if (document.visibilityState === "hidden") return;
      void refreshList(controller.signal).catch((err) => {
        if (controller.signal.aborted || isAbortError(err)) return;
        if (lostSession(err)) {
          onSessionLost();
          return;
        }
        if (!controller.signal.aborted) setNotice("No pude refrescar la cola.");
      });
    };
    tick();
    const timer = window.setInterval(tick, LIST_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") tick();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refreshList, onSessionLost]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setMessages([]);
      return;
    }
    const controller = new AbortController();
    const tick = () => {
      if (document.visibilityState === "hidden") return;
      void refreshThread(selectedId, controller.signal).catch((err) => {
        if (controller.signal.aborted || isAbortError(err)) return;
        if (lostSession(err)) {
          onSessionLost();
          return;
        }
        if (!controller.signal.aborted) setNotice("No pude refrescar el hilo.");
      });
    };
    tick();
    const timer = window.setInterval(tick, THREAD_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") tick();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [selectedId, refreshThread, onSessionLost]);

  useEffect(() => {
    if (rows.length === 0 || selectedId) return;
    const firstHuman = rows.find((row) => row.state === "DERIVADO_HUMANO" && !row.labwin_failed);
    setSelectedId((firstHuman ?? rows[0])?.id ?? null);
  }, [rows, selectedId]);

  const runAction = async (action: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    setNotice(null);
    try {
      await action();
      const refreshers: Promise<unknown>[] = [refreshList()];
      if (selectedId) refreshers.unshift(refreshThread(selectedId));
      await Promise.all(refreshers);
      return true;
    } catch (err) {
      if (lostSession(err)) {
        onSessionLost();
        return false;
      }
      // A holder conflict (ADR 0085) says who has it now; other 409s are a state the action does not fit.
      if (err instanceof ApiError && err.status === 409) {
        setNotice(err.data ? err.message : CONFLICT);
        // The queue and the thread are stale: show who has it now.
        void refreshList().catch(() => {});
        if (selectedId) void refreshThread(selectedId).catch(() => {});
      } else setNotice(err instanceof Error ? err.message : "No se pudo");
      return false;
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
    <TooltipProvider delayDuration={300}>
      <div className="relative flex h-full min-h-0 flex-col bg-background text-foreground">
        {view === "inbox" ? (
          <a href="#hilo" className="skip-link">
            Saltar al hilo
          </a>
        ) : null}
        <header className="flex h-12 shrink-0 items-center justify-between gap-4 px-4">
          <h1 className="font-heading text-[15px] font-semibold leading-none tracking-tight">
            <a href="#/">{labDisplayName}</a>
          </h1>
          <div className="flex items-center gap-1">
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
            <Tooltip>
              <TooltipTrigger asChild>
                <Button asChild variant="ghost" size="icon-sm" className="aria-[current=page]:bg-muted">
                  <a
                    href="#/config"
                    aria-label="Configuración"
                    aria-current={view !== "inbox" && view !== "profile" ? "page" : undefined}
                  >
                    <SettingsIcon />
                  </a>
                </Button>
              </TooltipTrigger>
              <TooltipContent>Configuración</TooltipContent>
            </Tooltip>
            <Separator orientation="vertical" className="mx-1.5 h-5 self-center" />
            <AccountMenu displayName={displayName} onLeave={onLeave} />
          </div>
        </header>
        <Separator />
        {view !== "inbox" ? (
          <SettingsLayout view={view} isAdmin={isAdmin}>
            {view === "coverage" ? <CoverageConfig onSessionLost={onSessionLost} /> : null}
            {view === "practices" ? <PracticesConfig onSessionLost={onSessionLost} /> : null}
            {view === "aliases" ? <PracticeAliases onSessionLost={onSessionLost} /> : null}
            {view === "operators" && isAdmin ? <OperatorsConfig onSessionLost={onSessionLost} /> : null}
            {view === "profile" ? <Profile onSessionLost={onSessionLost} onRenamed={setDisplayName} /> : null}
          </SettingsLayout>
        ) : null}
        <div
          className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[320px_minmax(0,1fr)_340px]"
          hidden={view !== "inbox"}
        >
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
            myId={myId}
            onSelect={(id) => {
              setNotice(null);
              setResolvedNotice(null);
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
            myId={myId}
            onTake={(expectedHolder) => void runAction(() => client.takeControl(selectedId!, expectedHolder))}
            onReturn={() => void runAction(() => client.returnControl(selectedId!))}
            onFinalize={(outcome, protocol) =>
              runAction(() => client.finalize(selectedId!, outcome, protocol))
            }
            onReport={async (note) => {
              try {
                await client.reportConversation(selectedId!, note);
              } catch (err) {
                if (lostSession(err)) onSessionLost();
                throw err;
              }
            }}
            onSend={(body) => runAction(() => client.sendMessage(selectedId!, body))}
          />
          <DossierPane
            detail={detail}
            client={client}
            busy={busy}
            notice={resolvedNotice}
            onResolvePractices={async (choices, removed, remember) => {
              let resumes: ResolveOut["resumes"] | null = null;
              const done = await runAction(async () => {
                resumes = (await client.resolvePractices(selectedId!, choices, removed, remember)).resumes;
              });
              if (done) setResolvedNotice(resumes === "now" ? RESUMED_NOW : RESUMED_LATER);
              return done;
            }}
          />
        </div>
      </div>
    </TooltipProvider>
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
  const title = row.labwin_failed ? "Hay que cargar un alta a mano" : "Hay que atender a alguien";
  const body = row.patient_name || row.wa_phone;
  new Notification(title, { body, tag: row.id });
}
