import { useState, type FormEvent, type KeyboardEvent } from "react";
import { CircleAlertIcon, ClockAlertIcon, LockIcon, MessageSquareIcon } from "lucide-react";

import type {
  AdminClient,
  CaseOutcome,
  ConversationDetailOut,
  ConversationOut,
  OperatorRef,
  MessageOut,
} from "../lib/types";
import { stateLabel } from "../lib/states";
import { dayKey, formatClock, formatDay, formatPhone, formatWait } from "../lib/time";
import { FinalizeDialog } from "./FinalizeDialog";
import { ReportDialog } from "./ReportDialog";
import { WhatsAppText } from "./WhatsAppText";
import { cn } from "@/lib/utils";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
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
  // Human messages carry their author (ADR 0085); «Operador» for older ones.
  operator: { label: "Operador", align: "end", variant: "tinted" },
};

type ThreadBlock =
  | { kind: "day"; key: string; label: string }
  | { kind: "group"; identity: Identity; author: OperatorRef | null; messages: MessageOut[] };

/** A group's header: the patient's name, «Bot», «Vos» or the operator who wrote it. */
function groupLabel(identity: Identity, author: OperatorRef | null, patientName: string | null, myId: string | null) {
  if (identity === "patient") return patientName ?? LOOK.patient.label;
  if (identity === "operator" && author) return author.id === myId ? "Vos" : author.display_name;
  return LOOK[identity].label;
}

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
    const author = identity === "operator" ? (message.author ?? null) : null;
    const tail = blocks.at(-1);
    // Two operators writing in a row are two groups, each under its name.
    if (tail?.kind === "group" && tail.identity === identity && tail.author?.id === author?.id) {
      tail.messages.push(message);
    } else {
      blocks.push({ kind: "group", identity, author, messages: [message] });
    }
  }
  return blocks;
}

type Chip = { label: string; variant: "human" | "destructive" | "secondary" | "ok" | "outline" };

/** The case's state as the operator reads it, next to the patient's name. */
/** «Tomada por vos» / «Tomada por Ana» (ADR 0085); plain «Tomada» when taken before holders existed. */
function takenLabel(holder: OperatorRef | null, myId: string | null): string {
  if (!holder) return "Tomada";
  return holder.id === myId ? "Tomada por vos" : `Tomada por ${holder.display_name}`;
}

function stateChip(state: string | undefined, labwinFailed: boolean, taken: string, closed: boolean): Chip | null {
  if (!state) return null;
  // Prepared, not written: reception loads it in LabWin by hand (ADR 0100).
  if (state === "PREINGRESO") return { label: "Para cargar en LabWin", variant: "human" };
  if (state === "DERIVADO_HUMANO") {
    return labwinFailed ? { label: "Cargar el alta a mano", variant: "destructive" } : { label: "Necesita persona", variant: "human" };
  }
  if (state === "CONTROLADO_POR_HUMANO") return { label: taken, variant: "secondary" };
  if (state === "DONE") return { label: "Confirmada", variant: "ok" };
  // «Finalizar» without an alta: general chat with nothing open, until the patient writes again.
  if (closed) return { label: "Cerrada", variant: "secondary" };
  return { label: stateLabel(state), variant: "outline" };
}

type Control = {
  taken: boolean;
  holder: OperatorRef | null;
  mine: boolean;
  heldByOther: boolean;
  canFinalize: boolean;
};

/** Who may do what with the thread. A taken conversation is its holder's (ADR 0085). */
function controlOf(
  conversation: ConversationOut | undefined,
  detail: ConversationDetailOut | null,
  myId: string | null,
): Control {
  const state = detail?.state ?? conversation?.state;
  const taken = state === "CONTROLADO_POR_HUMANO";
  // The detail is fresher than the queue row: once loaded, it alone says who has it.
  const source = detail ? detail.controlled_by : conversation?.controlled_by;
  const holder = taken ? (source ?? null) : null;
  const mine = holder !== null && holder.id === myId;
  const heldByOther = holder !== null && !mine;
  // The server refuses while the alta is in flight (ADR 0065): its outcome comes first.
  const canFinalize =
    ((taken && !heldByOther) || state === "DERIVADO_HUMANO" || state === "PREINGRESO") &&
    detail?.request?.status !== "WRITING";
  return { taken, holder, mine, heldByOther, canFinalize };
}

type Props = {
  client: AdminClient;
  conversation: ConversationOut | undefined;
  detail: ConversationDetailOut | null;
  messages: MessageOut[];
  busy: boolean;
  notice: string | null;
  /** The logged-in operator (`/admin/session`); null for the bearer. */
  myId: string | null;
  /** Whether the lab has several sedes; with one, naming it on every thread says nothing. */
  showSede: boolean;
  /** `expectedHolder`: who the panel showed holding it; the server refuses if that changed. */
  onTake: (expectedHolder: string | null) => void;
  onReturn: () => void;
  onFinalize: (outcome: CaseOutcome, protocol?: string) => Promise<boolean>;
  onReport: (note: string) => Promise<void>;
  onSend: (body: string) => Promise<boolean>;
};

export function ThreadPane({
  client,
  conversation,
  detail,
  messages,
  busy,
  notice,
  myId,
  showSede,
  onTake,
  onReturn,
  onFinalize,
  onReport,
  onSend,
}: Props) {
  // Who the operator was warned about; the dialog closes if that changes under it.
  const [confirmTake, setConfirmTake] = useState<OperatorRef | null>(null);
  const state = detail?.state ?? conversation?.state;
  const { taken, holder, mine, heldByOther, canFinalize } = controlOf(conversation, detail, myId);
  const canWrite = mine && !busy;
  // Taking it from someone else asks first; the server checks they still have it.
  const requestTake = () => (heldByOther ? setConfirmTake(holder) : onTake(null));
  if (confirmTake && confirmTake.id !== holder?.id) setConfirmTake(null);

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
        showSede={showSede}
        stateChangedAt={detail?.state_changed_at ?? conversation.state_changed_at}
        state={state}
        takenLabel={takenLabel(holder, myId)}
        canReturn={taken && !heldByOther}
        heldByOther={heldByOther}
        canFinalize={canFinalize}
        busy={busy}
        onTake={requestTake}
        onReturn={onReturn}
        onFinalize={onFinalize}
        onReport={onReport}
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
                                  {groupLabel(block.identity, block.author, patientName, myId)}
                                </MessageHeader>
                              ) : null}
                              <Bubble
                                variant={look.variant}
                                align={look.align}
                                className={message.type === "undelivered" ? "opacity-60" : undefined}
                              >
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
                              {message.type === "undelivered" ? (
                                // The text WhatsApp did not take, and why (ADR 0093).
                                <MessageFooter className="gap-1.5 text-destructive">
                                  <CircleAlertIcon aria-hidden className="size-3.5 shrink-0" />
                                  <span>No le llegó. {message.undelivered_reason}</span>
                                </MessageFooter>
                              ) : null}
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
        mine={mine}
        lockedBy={heldByOther ? (holder?.display_name ?? null) : null}
        windowClosed={windowClosed(conversation, state)}
        busy={busy}
        notice={notice}
        onTake={requestTake}
        onSend={onSend}
      />

      <AlertDialog open={confirmTake !== null} onOpenChange={(open) => (open ? null : setConfirmTake(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Quitarle la conversación a {confirmTake?.display_name}?</AlertDialogTitle>
            <AlertDialogDescription>
              La está atendiendo {confirmTake?.display_name}. Si la tomás, deja de poder escribirle al paciente.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction onClick={() => onTake(confirmTake?.id ?? null)}>Tomarla</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </main>
  );
}

type HeaderProps = {
  conversation: ConversationOut;
  showSede: boolean;
  stateChangedAt: string | null;
  state: string | undefined;
  takenLabel: string;
  canReturn: boolean;
  heldByOther: boolean;
  canFinalize: boolean;
  busy: boolean;
  onTake: () => void;
  onReturn: () => void;
  onFinalize: (outcome: CaseOutcome, protocol?: string) => Promise<boolean>;
  onReport: (note: string) => Promise<void>;
};

/** Who, in which state since when, and the thread's actions. */
function ThreadHeader({
  conversation,
  showSede,
  stateChangedAt,
  state,
  takenLabel,
  canReturn,
  heldByOther,
  canFinalize,
  busy,
  onTake,
  onReturn,
  onFinalize,
  onReport,
}: HeaderProps) {
  const phone = formatPhone(conversation.wa_phone);
  const patientName = conversation.patient_name?.trim() || null;
  const chip = stateChip(state, conversation.labwin_failed, takenLabel, Boolean(conversation.closed_at));
  const since = formatWait(stateChangedAt);
  const ago = since === "sin reloj" ? null : since === "recién" ? since : `hace ${since}`;
  const meta = [showSede ? conversation.sede_name : null, ago].filter(Boolean).join(" · ");
  return (
    <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 px-5 py-3">
      {/* Below ~12rem for the name, the actions wrap to their own line (phones). */}
      <div className="grid min-w-0 flex-1 basis-48 gap-0.5">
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
      <div className="flex shrink-0 items-center gap-2">
        <ReportDialog onReport={onReport} />
        {canFinalize ? <FinalizeDialog busy={busy} onFinalize={onFinalize} /> : null}
        <ControlButton canReturn={canReturn} heldByOther={heldByOther} busy={busy} onTake={onTake} onReturn={onReturn} />
      </div>
    </header>
  );
}

function ControlButton({
  canReturn,
  heldByOther,
  busy,
  onTake,
  onReturn,
}: {
  canReturn: boolean;
  heldByOther: boolean;
  busy: boolean;
  onTake: () => void;
  onReturn: () => void;
}) {
  if (canReturn) {
    return (
      <Button type="button" variant="outline" size="sm" onClick={onReturn} disabled={busy}>
        Devolver al bot
      </Button>
    );
  }
  return (
    <Button type="button" size="sm" variant={heldByOther ? "outline" : "default"} onClick={onTake} disabled={busy}>
      {heldByOther ? "Quitarle la conversación" : "Tomar el hilo"}
    </Button>
  );
}

const WHATSAPP_WINDOW_MS = 24 * 60 * 60 * 1000;
/** What WhatsApp takes in one text; the server refuses more (ADR 0093). */
const MAX_MESSAGE_LENGTH = 4096;
/** The counter shows from here on. */
const SHOW_COUNT_FROM = MAX_MESSAGE_LENGTH - 500;

/** A person's case whose patient last wrote over a day ago (ADR 0090): free text would bounce. */
function windowClosed(conversation: ConversationOut, state: string | undefined): boolean {
  if (state !== "DERIVADO_HUMANO" && state !== "CONTROLADO_POR_HUMANO" && state !== "PREINGRESO")
    return false;
  const last = conversation.last_inbound_at ? Date.parse(conversation.last_inbound_at) : Number.NaN;
  return !Number.isNaN(last) && Date.now() - last > WHATSAPP_WINDOW_MS;
}

function ThreadComposer({
  canWrite,
  mine,
  lockedBy,
  windowClosed,
  busy,
  notice,
  onTake,
  onSend,
}: {
  canWrite: boolean;
  /** Only the holder writes (ADR 0085). */
  mine: boolean;
  /** Who has it when it is not the caller. */
  lockedBy: string | null;
  /** Over a day since the patient wrote: WhatsApp refuses free text until they write again. */
  windowClosed: boolean;
  busy: boolean;
  notice: string | null;
  onTake: () => void;
  onSend: (body: string) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState("");
  // «Tomar y escribir» lands the cursor in the box once the thread is taken.
  const [focusOnTake, setFocusOnTake] = useState(false);

  // Code points, as the server counts them.
  const length = [...draft.trim()].length;
  const tooLong = length > MAX_MESSAGE_LENGTH;

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const body = draft.trim();
    if (!body || !canWrite || tooLong) return;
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

  const alert = (
    <>
      {notice ? (
        <Alert variant="destructive" className="mb-2">
          <AlertTitle>No se pudo</AlertTitle>
          <AlertDescription>{notice}</AlertDescription>
        </Alert>
      ) : null}
      {windowClosed ? (
        <Alert className="mb-2">
          <ClockAlertIcon />
          <AlertTitle>Fuera de las 24 h de WhatsApp</AlertTitle>
          <AlertDescription>
            El paciente escribió hace más de un día: WhatsApp no deja mandarle un mensaje hasta que vuelva a escribir.
          </AlertDescription>
        </Alert>
      ) : null}
    </>
  );

  if (!mine) {
    return (
      <div className="px-5 py-3">
        {alert}
        <Item variant="muted" size="sm">
          <ItemMedia variant="icon">
            <LockIcon />
          </ItemMedia>
          <ItemContent>
            <ItemDescription>
              {lockedBy
                ? `La está atendiendo ${lockedBy}. Para escribir, quitásela.`
                : "Tomá el hilo para escribirle al paciente."}
            </ItemDescription>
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
              {lockedBy ? "Quitarle y escribir" : "Tomar y escribir"}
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
              aria-invalid={tooLong || undefined}
              className="min-h-16"
            />
            <InputGroupAddon align="block-end" className="justify-between">
              <p id="thread-draft-hint" className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Kbd>Enter</Kbd> envía ·
                <KbdGroup>
                  <Kbd>Shift</Kbd>+<Kbd>Enter</Kbd>
                </KbdGroup>
                renglón
                {length >= SHOW_COUNT_FROM ? (
                  <span className={cn("tabular-nums", tooLong && "text-destructive")}>
                    · {length}/{MAX_MESSAGE_LENGTH}
                    {tooLong ? " — partilo en dos" : null}
                  </span>
                ) : null}
              </p>
              {/* aria-disabled, not disabled: InputGroup greys itself out for any disabled child. */}
              <InputGroupButton
                type="submit"
                variant="default"
                size="sm"
                aria-disabled={!canWrite || !draft.trim() || tooLong || undefined}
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
