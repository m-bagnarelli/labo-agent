import { useState, type FormEvent, type KeyboardEvent } from "react";

import type { AdminClient, ConversationDetailOut, ConversationOut, MessageOut } from "../lib/types";
import { formatClock, formatPhone } from "../lib/time";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Bubble, BubbleContent } from "@/components/ui/bubble";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldLabel } from "@/components/ui/field";
import {
  Message,
  MessageContent,
  MessageFooter,
  MessageHeader,
} from "@/components/ui/message";
import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
} from "@/components/ui/message-scroller";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import { OrderPhoto } from "./OrderPhoto";

type Identity = "patient" | "agent" | "operator";

function identityOf(message: MessageOut): Identity {
  if (message.direction === "in") return "patient";
  if (message.source === "human") return "operator";
  return "agent";
}

const LOOK: Record<
  Identity,
  { label: string; align: "start" | "end"; variant: "outline" | "muted" | "default" }
> = {
  patient: { label: "Paciente", align: "start", variant: "outline" },
  agent: { label: "Labo", align: "end", variant: "muted" },
  operator: { label: "Operador", align: "end", variant: "default" },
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
  const taken = (detail?.state ?? conversation?.state) === "CONTROLADO_POR_HUMANO";
  const canWrite = taken && !busy;

  if (!conversation) {
    return (
      <section className="flex h-full min-h-0 items-center justify-center bg-background">
        <Empty className="border-0">
          <EmptyHeader>
            <EmptyTitle>Elegí una conversación</EmptyTitle>
            <EmptyDescription>La cola de la izquierda.</EmptyDescription>
          </EmptyHeader>
        </Empty>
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
    <section className="flex h-full min-h-0 min-w-0 flex-col bg-background">
      <header className="flex items-center justify-between gap-3 px-5 py-3">
        <div className="min-w-0">
          {patientName ? (
            <>
              <p className="truncate font-medium">{patientName}</p>
              <p className="font-mono text-[11px] text-muted-foreground">
                {phone}
                {conversation.sede_name ? ` · ${conversation.sede_name}` : ""}
              </p>
            </>
          ) : (
            <>
              <p className="truncate font-medium font-mono">{phone}</p>
              {conversation.sede_name ? (
                <p className="text-[11px] text-muted-foreground">{conversation.sede_name}</p>
              ) : null}
            </>
          )}
        </div>
        <div className="flex shrink-0 gap-2">
          {taken ? (
            <Button type="button" variant="outline" size="sm" onClick={onReturn} disabled={busy}>
              Devolver el hilo
            </Button>
          ) : (
            <Button type="button" size="sm" onClick={onTake} disabled={busy}>
              Tomar el hilo
            </Button>
          )}
        </div>
      </header>
      <Separator />

      <div className="min-h-0 flex-1">
        <MessageScrollerProvider key={conversation.id} autoScroll defaultScrollPosition="end">
          <MessageScroller>
            <MessageScrollerViewport aria-label="Mensajes del hilo">
              <MessageScrollerContent className="gap-4 px-5 py-5">
                {messages.map((message) => {
                  const identity = identityOf(message);
                  const look = LOOK[identity];
                  return (
                    <MessageScrollerItem
                      key={message.id}
                      messageId={message.id}
                      scrollAnchor={identity === "patient"}
                    >
                      <Message align={look.align}>
                        <MessageContent>
                          <MessageHeader>{look.label}</MessageHeader>
                          <Bubble variant={look.variant} align={look.align}>
                            <BubbleContent>
                              {message.content ? (
                                <p className="whitespace-pre-wrap">{message.content}</p>
                              ) : null}
                              {message.has_media ? (
                                <OrderPhoto client={client} messageId={message.id} />
                              ) : null}
                            </BubbleContent>
                          </Bubble>
                          <MessageFooter>{formatClock(message.created_at)}</MessageFooter>
                        </MessageContent>
                      </Message>
                    </MessageScrollerItem>
                  );
                })}
              </MessageScrollerContent>
            </MessageScrollerViewport>
            <MessageScrollerButton />
          </MessageScroller>
        </MessageScrollerProvider>
      </div>

      <Separator />
      <form onSubmit={submit} className="px-5 py-3">
        {notice ? (
          <Alert variant="destructive" className="mb-2">
            <AlertDescription>{notice}</AlertDescription>
          </Alert>
        ) : null}
        <Field data-disabled={!canWrite || undefined}>
          <FieldLabel htmlFor="thread-draft" className="sr-only">
            Mensaje al paciente
          </FieldLabel>
          <Textarea
            id="thread-draft"
            name="body"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={onKey}
            rows={2}
            disabled={!canWrite}
            placeholder={taken ? "Escribí al paciente…" : "Tomá el hilo para escribir"}
            aria-describedby="thread-draft-hint"
            className="min-h-16 resize-none"
          />
        </Field>
        <div className="mt-2 flex items-center justify-between">
          <p id="thread-draft-hint" className="text-[11px] text-muted-foreground">
            {taken
              ? "Enter envía · Shift+Enter renglón"
              : "Tomá el hilo para poder escribirle al paciente"}
          </p>
          <Button type="submit" size="sm" disabled={!canWrite || !draft.trim()}>
            Enviar
          </Button>
        </div>
      </form>
    </section>
  );
}
