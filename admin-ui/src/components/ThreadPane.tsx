import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import type { AdminClient, ConversationDetailOut, ConversationOut, MessageOut } from "../lib/types";
import { formatClock, formatPhone } from "../lib/time";
import { OrderPhoto } from "./OrderPhoto";

type Identity = "patient" | "agent" | "operator";

function identityOf(message: MessageOut): Identity {
  if (message.direction === "in") return "patient";
  if (message.source === "human") return "operator";
  return "agent";
}

const IDENTITY_COPY: Record<Identity, { label: string; align: string; bubble: string }> = {
  patient: {
    label: "Paciente",
    align: "items-start",
    bubble: "bg-[var(--bg-overlay)] text-[var(--text)]",
  },
  agent: {
    label: "Labo",
    align: "items-end",
    bubble: "border border-[var(--line)] bg-[var(--bg-raised)] text-[var(--text)]",
  },
  operator: {
    label: "Operador",
    align: "items-end",
    bubble: "bg-[var(--accent)] text-[var(--accent-fg)]",
  },
};

type Props = {
  client: AdminClient;
  conversation: ConversationOut | undefined;
  detail: ConversationDetailOut | null;
  messages: MessageOut[];
  busy: boolean;
  notice: string | null;
  onTake: () => void;
  onReturn: () => void;
  onSend: (body: string) => Promise<void>;
};

export function ThreadPane({
  client,
  conversation,
  detail,
  messages,
  busy,
  notice,
  onTake,
  onReturn,
  onSend,
}: Props) {
  const [draft, setDraft] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const taken = (detail?.state ?? conversation?.state) === "CONTROLADO_POR_HUMANO";

  useEffect(() => {
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [messages.length, conversation?.id]);

  if (!conversation) {
    return (
      <section className="flex h-full items-center justify-center bg-[var(--bg-raised)] text-sm text-[var(--text-muted)]">
        Elegí una conversación de la cola.
      </section>
    );
  }

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const body = draft.trim();
    if (!body || busy) return;
    setDraft("");
    await onSend(body);
  };

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submit();
    }
  };

  return (
    <section className="flex h-full min-h-0 min-w-0 flex-col bg-[var(--bg-raised)]">
      <header className="flex items-center justify-between gap-3 border-b border-[var(--line)] px-5 py-3">
        <div className="min-w-0">
          <p className="truncate font-medium">
            {conversation.patient_name || formatPhone(conversation.wa_phone)}
          </p>
          <p className="font-mono text-[11px] text-[var(--text-faint)]">
            {formatPhone(conversation.wa_phone)}
            {conversation.sede_name ? ` · ${conversation.sede_name}` : ""}
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          {taken ? (
            <button
              type="button"
              onClick={onReturn}
              disabled={busy}
              className="rounded-md border border-[var(--line-strong)] px-3 py-1.5 text-xs hover:bg-[var(--bg-hover)]"
            >
              Devolver el hilo
            </button>
          ) : (
            <button
              type="button"
              onClick={onTake}
              disabled={busy}
              className="rounded-md bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-fg)]"
            >
              Tomar el hilo
            </button>
          )}
        </div>
      </header>

      <div ref={scroller} className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-5">
        {messages.map((message) => {
          const identity = identityOf(message);
          const look = IDENTITY_COPY[identity];
          return (
            <article key={message.id} className={`flex flex-col ${look.align}`}>
              <p className="mb-1 font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--text-faint)]">
                {look.label}
                <span className="ml-2 normal-case tracking-normal">{formatClock(message.created_at)}</span>
              </p>
              <div className={`max-w-[85%] rounded-2xl px-3.5 py-2.5 text-[13.5px] leading-relaxed ${look.bubble}`}>
                {message.content ? <p className="whitespace-pre-wrap">{message.content}</p> : null}
                {message.has_media ? <OrderPhoto client={client} messageId={message.id} /> : null}
              </div>
            </article>
          );
        })}
      </div>

      <form onSubmit={submit} className="border-t border-[var(--line)] px-5 py-3">
        {notice ? <p className="mb-2 text-xs text-[var(--fail)]">{notice}</p> : null}
        <label htmlFor="thread-draft" className="sr-only">
          Mensaje al paciente
        </label>
        <textarea
          id="thread-draft"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onKey}
          rows={2}
          placeholder="Escribí al paciente…"
          className="w-full resize-none rounded-lg border border-[var(--line)] bg-[var(--bg)] px-3 py-2 outline-none focus:border-[var(--line-strong)]"
        />
        <div className="mt-2 flex items-center justify-between">
          <p className="text-[11px] text-[var(--text-faint)]">Enter envía · Shift+Enter renglón</p>
          <button
            type="submit"
            disabled={busy || !draft.trim()}
            className="rounded-md bg-[var(--text)] px-3 py-1.5 text-xs font-semibold text-[var(--bg)] disabled:opacity-40"
          >
            Enviar
          </button>
        </div>
      </form>
    </section>
  );
}
