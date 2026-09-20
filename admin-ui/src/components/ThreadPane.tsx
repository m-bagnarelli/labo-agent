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
    bubble: "bg-(--bg-overlay) text-(--text)",
  },
  agent: {
    label: "Labo",
    align: "items-end",
    bubble: "border border-(--line) bg-(--bg-raised) text-(--text)",
  },
  operator: {
    label: "Operador",
    align: "items-end",
    bubble: "bg-(--accent) text-(--accent-fg)",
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
  const canWrite = taken && !busy;

  useEffect(() => {
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [messages.length, conversation?.id]);

  if (!conversation) {
    return (
      <section className="flex h-full items-center justify-center bg-(--bg-raised) text-sm text-(--text-muted)">
        Elegí una conversación de la cola.
      </section>
    );
  }

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const body = draft.trim();
    if (!body || !canWrite) return;
    setDraft("");
    await onSend(body);
  };

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    event.preventDefault();
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || !canWrite) return;
    void submit();
  };

  const phone = formatPhone(conversation.wa_phone);
  const patientName = conversation.patient_name?.trim() || null;

  return (
    <section className="flex h-full min-h-0 min-w-0 flex-col bg-(--bg-raised)">
      <header className="flex items-center justify-between gap-3 border-b border-(--line) px-5 py-3">
        <div className="min-w-0">
          {patientName ? (
            <>
              <p className="truncate font-medium">{patientName}</p>
              <p className="font-mono text-[11px] text-(--text-faint)">
                {phone}
                {conversation.sede_name ? ` · ${conversation.sede_name}` : ""}
              </p>
            </>
          ) : (
            <>
              <p className="truncate font-medium font-mono">{phone}</p>
              {conversation.sede_name ? (
                <p className="text-[11px] text-(--text-faint)">{conversation.sede_name}</p>
              ) : null}
            </>
          )}
        </div>
        <div className="flex shrink-0 gap-2">
          {taken ? (
            <button
              type="button"
              onClick={onReturn}
              disabled={busy}
              className="rounded-md border border-(--line-strong) px-3 py-1.5 text-xs hover:bg-(--bg-hover)"
            >
              Devolver el hilo
            </button>
          ) : (
            <button
              type="button"
              onClick={onTake}
              disabled={busy}
              className="rounded-md bg-(--accent) px-3 py-1.5 text-xs font-semibold text-(--accent-fg)"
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
              <p className="mb-1 font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">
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

      <form onSubmit={submit} className="border-t border-(--line) px-5 py-3">
        {notice ? <p className="mb-2 text-xs text-(--fail)">{notice}</p> : null}
        <label htmlFor="thread-draft" className="sr-only">
          Mensaje al paciente
        </label>
        <textarea
          id="thread-draft"
          name="body"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onKey}
          rows={2}
          disabled={!canWrite}
          placeholder={taken ? "Escribí al paciente…" : "Tomá el hilo para escribir"}
          aria-describedby="thread-draft-hint"
          className="w-full resize-none rounded-lg border border-(--line) bg-(--bg) px-3 py-2 outline-none focus:border-(--line-strong) disabled:opacity-40"
        />
        <div className="mt-2 flex items-center justify-between">
          <p id="thread-draft-hint" className="text-[11px] text-(--text-faint)">
            {taken
              ? "Enter envía · Shift+Enter renglón"
              : "Tomá el hilo para poder escribirle al paciente"}
          </p>
          <button
            type="submit"
            disabled={!canWrite || !draft.trim()}
            className="rounded-md bg-(--text) px-3 py-1.5 text-xs font-semibold text-(--bg) disabled:opacity-40"
          >
            Enviar
          </button>
        </div>
      </form>
    </section>
  );
}
