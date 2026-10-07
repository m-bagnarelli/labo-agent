import { useState, type FormEvent, type KeyboardEvent } from "react";
import { LockIcon, MessageSquareIcon } from "lucide-react";

import type {
  AdminClient,
  CaseOutcome,
  ConversationDetailOut,
  ConversationOut,
  MessageOut,
} from "../lib/types";
import { stateLabel } from "../lib/states";
import { dayKey, formatClock, formatDay, formatPhone, formatWait } from "../lib/time";
import { FinalizeDialog } from "./FinalizeDialog";
import { WhatsAppText } from "./WhatsAppText";
import { cn } from "@/lib/utils";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Bubble, BubbleContent } from "@/components/ui/bubble";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Item, ItemActions, ItemContent, ItemDescription, ItemMedia } from "@/components/ui/item";
import { Kbd, KbdGroup } from "@/components/ui/kbd";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupTextarea,
} from "@/components/ui/input-group";
import { Marker, MarkerContent } from "@/components/ui/marker";
import {
  Message,
  MessageContent,
  MessageFooter,
  MessageGroup,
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
import { OrderPhoto } from "./OrderPhoto";

type Identity = "patient" | "agent" | "operator";

function identityOf(message: MessageOut): Identity {
  if (message.direction === "in") return "patient";
  if (message.source === "human") return "operator";
  return "agent";
}

const LOOK: Record<
  Identity,
  { label: string; align: "start" | "end"; variant: "outline" | "muted" | "tinted" }
> = {
  // The patient's group is labeled with their name when the case has one.
  patient: { label: "Paciente", align: "start", variant: "outline" },
  agent: { label: "Bot", align: "end", variant: "muted" },
  operator: { label: "Vos", align: "end", variant: "tinted" },
};

type ThreadBlock =
  | { kind: "day"; key: string; label: string }
  | { kind: "group"; identity: Identity; messages: MessageOut[] };

function threadBlocks(messages: MessageOut[]): ThreadBlock[] {
  const blocks: ThreadBlock[] = [];
  let currentDay: string | null = null;
  for (const message of messages) {
    const day = dayKey(message.created_at);
    if (day !== currentDay) {
      blocks.push({ kind: "day", key: day, label: formatDay(message.created_at) });
      currentDay = day;
    }
    const identity = identityOf(message);
    const tail = blocks.at(-1);
    if (tail?.kind === "group" && tail.identity === identity) {
      tail.messages.push(message);
    } else {
      blocks.push({ kind: "group", identity, messages: [message] });
    }
  }
  return blocks;
}

type Chip = { label: string; variant: "human" | "destructive" | "secondary" | "ok" | "outline" };

/** The case's state as the operator reads it, next to the patient's name. */
function stateChip(state: string | undefined, labwinFailed: boolean): Chip | null {
  if (!state) return null;
  if (state === "DERIVADO_HUMANO") {
    return labwinFailed ? { label: "Cargar el alta a mano", variant: "destructive" } : { label: "Necesita persona", variant: "human" };
  }
  if (state === "CONTROLADO_POR_HUMANO") return { label: "Tomada", variant: "secondary" };
  if (state === "DONE") return { label: "Confirmada", variant: "ok" };
  return { label: stateLabel(state), variant: "outline" };
}

type Props = {
  client: AdminClient;
  conversation: ConversationOut | undefined;
  detail: ConversationDetailOut | null;
  messages: MessageOut[];
  busy: boolean;
  notice: string | null;
  onTake: () => void;
  onReturn: () => void;
  onFinalize: (outcome: CaseOutcome, protocol?: string) => Promise<boolean>;
  onSend: (body: string) => Promise<boolean>;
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
  onFinalize,
  onSend,
}: Props) {
  const state = detail?.state ?? conversation?.state;
  const taken = state === "CONTROLADO_POR_HUMANO";
  // The server refuses while the alta is in flight (ADR 0065): its outcome comes first.
  const canFinalize =
    (taken || state === "DERIVADO_HUMANO") && detail?.request?.status !== "WRITING";
  const canWrite = taken && !busy;

  if (!conversation) {
    return (
      <main
        id="hilo"
        tabIndex={-1}
        className="flex h-full min-h-0 items-center justify-center bg-card outline-none"
      >
        <Empty className="border-0">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <MessageSquareIcon />
            </EmptyMedia>
            <EmptyTitle>Elegí una conversación</EmptyTitle>
            <EmptyDescription>La cola de la izquierda.</EmptyDescription>
          </EmptyHeader>
        </Empty>
      </main>
    );
  }

  const patientName = conversation.patient_name?.trim() || null;
  const blocks = threadBlocks(messages);

  return (
    <main id="hilo" tabIndex={-1} className="flex h-full min-h-0 min-w-0 flex-col bg-card outline-none">
      <ThreadHeader
        conversation={conversation}
        stateChangedAt={detail?.state_changed_at ?? conversation.state_changed_at}
        state={state}
        taken={taken}
        canFinalize={canFinalize}
        busy={busy}
        onTake={onTake}
        onReturn={onReturn}
        onFinalize={onFinalize}
      />
      <Separator />

      <div className="min-h-0 flex-1">
        <MessageScrollerProvider key={conversation.id} autoScroll defaultScrollPosition="end">
          <MessageScroller>
            <MessageScrollerViewport aria-label="Mensajes del hilo">
              <MessageScrollerContent className="gap-4 px-5 py-5">
                {blocks.map((block) => {
                  if (block.kind === "day") {
                    return (
                      <MessageScrollerItem key={`day-${block.key}`} messageId={`day-${block.key}`}>
                        <Marker variant="separator">
                          <MarkerContent>{block.label}</MarkerContent>
                        </Marker>
                      </MessageScrollerItem>
                    );
                  }
                  const look = LOOK[block.identity];
                  const firstId = block.messages[0]?.id;
                  if (!firstId) return null;
                  return (
                    // No scrollAnchor: an anchored patient block is pinned to the top
                    // with blank space below it; the operator follows the last message.
                    <MessageScrollerItem key={firstId} messageId={firstId}>
                      <MessageGroup>
                        {block.messages.map((message, index) => (
                          <Message key={message.id} align={look.align}>
                            <MessageContent>
                              {index === 0 ? (
                                <MessageHeader>
                                  {block.identity === "patient" && patientName ? patientName : look.label}
                                </MessageHeader>
                              ) : null}
                              <Bubble variant={look.variant} align={look.align}>
                                <BubbleContent>
                                  {message.content ? (
                                    <WhatsAppText text={message.content} />
                                  ) : null}
                                  {message.has_media ? (
                                    <OrderPhoto
                                      client={client}
                                      messageId={message.id}
                                      pdf={message.type === "pdf"}
                                    />
                                  ) : null}
                                </BubbleContent>
                              </Bubble>
                              {index === block.messages.length - 1 ? (
                                <MessageFooter>{formatClock(message.created_at)}</MessageFooter>
                              ) : null}
                            </MessageContent>
                          </Message>
                        ))}
                      </MessageGroup>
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
      <ThreadComposer
        key={conversation.id}
        canWrite={canWrite}
        taken={taken}
        busy={busy}
        notice={notice}
        onTake={onTake}
        onSend={onSend}
      />
    </main>
  );
}

type HeaderProps = {
  conversation: ConversationOut;
  stateChangedAt: string | null;
  state: string | undefined;
  taken: boolean;
  canFinalize: boolean;
  busy: boolean;
  onTake: () => void;
  onReturn: () => void;
  onFinalize: (outcome: CaseOutcome, protocol?: string) => Promise<boolean>;
};

/** Who, in which state since when, and the thread's actions. */
function ThreadHeader({
  conversation,
  stateChangedAt,
  state,
  taken,
  canFinalize,
  busy,
  onTake,
  onReturn,
  onFinalize,
}: HeaderProps) {
  const phone = formatPhone(conversation.wa_phone);
  const patientName = conversation.patient_name?.trim() || null;
  const chip = stateChip(state, conversation.labwin_failed);
  const since = formatWait(stateChangedAt);
  const ago = since === "sin reloj" ? null : since === "recién" ? since : `hace ${since}`;
  const meta = [conversation.sede_name, ago].filter(Boolean).join(" · ");
  return (
    <header className="flex items-center justify-between gap-3 px-5 py-3">
      <div className="grid min-w-0 gap-0.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <h2 className={cn("truncate text-[15px] font-semibold tracking-tight", !patientName && "font-mono")}>
            {patientName ?? phone}
          </h2>
          {chip ? (
            <Badge variant={chip.variant} className="shrink-0">
              {chip.label}
            </Badge>
          ) : null}
        </div>
        <p className="truncate text-xs text-muted-foreground">
          {patientName ? <span className="font-mono">{phone}</span> : null}
          {patientName && meta ? " · " : null}
          {meta}
        </p>
      </div>
      <div className="flex shrink-0 gap-2">
        {canFinalize ? <FinalizeDialog busy={busy} onFinalize={onFinalize} /> : null}
        {taken ? (
          <Button type="button" variant="outline" size="sm" onClick={onReturn} disabled={busy}>
            Devolver al bot
          </Button>
        ) : (
          <Button type="button" size="sm" onClick={onTake} disabled={busy}>
            Tomar el hilo
          </Button>
        )}
      </div>
    </header>
  );
}

function ThreadComposer({
  canWrite,
  taken,
  busy,
  notice,
  onTake,
  onSend,
}: {
  canWrite: boolean;
  taken: boolean;
  busy: boolean;
  notice: string | null;
  onTake: () => void;
  onSend: (body: string) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState("");
  // «Tomar y escribir» lands the cursor in the box once the thread is taken.
  const [focusOnTake, setFocusOnTake] = useState(false);

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const body = draft.trim();
    if (!body || !canWrite) return;
    setDraft("");
    const ok = await onSend(body);
    if (!ok) setDraft(body);
  };

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    event.preventDefault();
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || !canWrite) return;
    void submit();
  };

  const alert = notice ? (
    <Alert variant="destructive" className="mb-2">
      <AlertTitle>No se pudo</AlertTitle>
      <AlertDescription>{notice}</AlertDescription>
    </Alert>
  ) : null;

  if (!taken) {
    return (
      <div className="px-5 py-3">
        {alert}
        <Item variant="muted" size="sm">
          <ItemMedia variant="icon">
            <LockIcon />
          </ItemMedia>
          <ItemContent>
            <ItemDescription>Tomá el hilo para escribirle al paciente.</ItemDescription>
          </ItemContent>
          <ItemActions>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => {
                setFocusOnTake(true);
                onTake();
              }}
            >
              Tomar y escribir
            </Button>
          </ItemActions>
        </Item>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="px-5 py-3">
      {alert}
      <FieldGroup className="gap-2">
        <Field data-disabled={!canWrite || undefined}>
          <FieldLabel htmlFor="thread-draft" className="sr-only">
            Mensaje al paciente
          </FieldLabel>
          <InputGroup className="h-auto min-h-16">
            <InputGroupTextarea
              id="thread-draft"
              name="body"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onKey}
              rows={2}
              disabled={!canWrite}
              placeholder="Escribí al paciente…"
              autoFocus={focusOnTake}
              aria-describedby="thread-draft-hint"
              className="min-h-16"
            />
            <InputGroupAddon align="block-end" className="justify-between">
              <p id="thread-draft-hint" className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Kbd>Enter</Kbd> envía ·
                <KbdGroup>
                  <Kbd>Shift</Kbd>+<Kbd>Enter</Kbd>
                </KbdGroup>
                renglón
              </p>
              {/* aria-disabled, not disabled: InputGroup greys itself out for any disabled child. */}
              <InputGroupButton
                type="submit"
                variant="default"
                size="sm"
                aria-disabled={!canWrite || !draft.trim() || undefined}
                className="aria-disabled:pointer-events-none aria-disabled:opacity-50"
              >
                Enviar
              </InputGroupButton>
            </InputGroupAddon>
          </InputGroup>
        </Field>
      </FieldGroup>
    </form>
  );
}
