import { useState } from "react";

import { ChevronRightIcon, SparklesIcon } from "lucide-react";

import type { DeskRunOut, DeskToolCallOut, LlmCallOut, LlmTurnOut } from "../lib/types";
import { formatClock } from "../lib/time";
import { yesNo } from "../lib/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Separator } from "@/components/ui/separator";

type Props = {
  turns: LlmTurnOut[];
};

const HAIKU_INTENT_LABELS: Record<string, string> = {
  faq_hours: "Horarios",
  faq_coverage: "Cobertura",
  faq_prep: "Preparación",
  order_photo: "Orden",
  estudio_sin_orden: "Estudio sin orden",
  fill_slot: "Dato pedido",
  confirm: "Confirmación",
  human: "Persona",
  out_of_scope: "Fuera de tema",
  other: "Otro",
};

const HAIKU_ACTION_LABELS: Record<string, string> = {
  answer_faq: "Responder la consulta",
  invite_photo: "Pedir foto de la orden",
  ask_slot: "Pedir un dato",
  confirm: "Confirmar",
  handoff: "Derivar",
  none: "Nada",
};

export function DossierLlmDebug({ turns }: Props) {
  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button type="button" variant="ghost" size="sm" className="shrink-0 text-muted-foreground">
          <SparklesIcon data-icon="inline-start" />
          Agente
          {turns.length > 0 ? (
            <Badge variant="secondary" className="tabular">
              {turns.length}
            </Badge>
          ) : null}
        </Button>
      </SheetTrigger>
      <SheetContent side="right" className="w-full gap-0 p-0 data-[side=right]:sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle>Agente y respuesta</SheetTitle>
          <SheetDescription>
            Turnos más nuevos primero: qué anotó, qué consultó y qué respondió con cada mensaje.
          </SheetDescription>
        </SheetHeader>
        <Separator />
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">
          {turns.length === 0 ? (
            <Empty className="border-0">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <SparklesIcon />
                </EmptyMedia>
                <EmptyTitle>Sin turnos del agente</EmptyTitle>
                <EmptyDescription>
                  Todavía no hay un turno de texto del agente en este hilo.
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          ) : (
            <ol className="flex flex-col gap-3">
              {turns.map((turn, index) => (
                <TurnCard key={turn.id} turn={turn} startOpen={index === 0} />
              ))}
            </ol>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}

function TurnCard({ turn, startOpen }: { turn: LlmTurnOut; startOpen: boolean }) {
  const [expanded, setExpanded] = useState(startOpen);
  const excerpt = turn.patient_text?.trim() || "turno de texto";
  return (
    <li>
      <details
        className="group/turn rounded-lg border bg-card"
        open={expanded}
        onToggle={(event) => setExpanded(event.currentTarget.open)}
      >
        <summary className="flex cursor-pointer list-none items-start gap-3 rounded-lg px-4 py-3 outline-none hover:bg-muted/50 focus-visible:ring-3 focus-visible:ring-ring/50 [&::-webkit-details-marker]:hidden">
          <ChevronRightIcon
            aria-hidden
            className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform group-open/turn:rotate-90"
          />
          <span className="min-w-0 flex-1">
            <span className="block font-mono text-xs text-muted-foreground">
              {formatClock(turn.created_at)}
            </span>
            <span className="mt-1 block text-sm leading-snug">{clip(excerpt, 140)}</span>
            <span className="mt-2 flex flex-wrap gap-1.5">
              {turn.desk ? (
                turn.desk.map((run, index) => <DeskChip key={index} run={run} />)
              ) : (
                <>
                  <StatusChip engine="agent" call={turn.haiku} />
                  {turn.haiku_render ? <StatusChip engine="Compose" call={turn.haiku_render} /> : null}
                </>
              )}
            </span>
          </span>
        </summary>
        {turn.desk ? (
          <div className="flex flex-col gap-4 px-4 py-4">
            {turn.desk.map((run, index) => (
              <DeskRunPanel key={index} run={run} followup={index > 0} />
            ))}
          </div>
        ) : (
          <div className="llm-debug-calls px-4 py-4">
            <HaikuPanel call={turn.haiku} />
            <ComposePanel call={turn.haiku_render} />
          </div>
        )}
      </details>
    </li>
  );
}

const TOOL_LABELS: Record<string, string> = {
  record_field: "Anotó un dato",
  record_practices: "Anotó estudios",
  lookup_coverage: "Consultó cobertura",
  opening_hours: "Consultó horarios",
  preparation: "Consultó preparación",
  complete_request: "Completó el pedido",
  confirm_order: "Confirmó el alta",
  hand_off: "Derivó a una persona",
};

const FIELD_LABELS: Record<string, string> = {
  insurer: "Cobertura",
  particular: "Particular",
  sede: "Sede",
  dni: "DNI",
  has_order: "Tiene orden",
};

function DeskChip({ run }: { run: DeskRunOut }) {
  const derived = run.status === "derived";
  return <Badge variant={derived ? "destructive" : "ok"}>{derived ? "Derivó" : "Respondió"}</Badge>;
}

function DeskRunPanel({ run, followup }: { run: DeskRunOut; followup: boolean }) {
  const calls = run.steps.flatMap((step) => step.tools);
  return (
    <article>
      <p className="font-heading text-sm font-semibold text-patient">
        {followup ? "Agente · después de leer la orden" : "Agente · herramientas"}
      </p>
      {calls.length === 0 ? (
        <p className="mt-2 text-sm text-muted-foreground">Respondió sin usar herramientas.</p>
      ) : (
        <ol className="mt-2 flex flex-col gap-1.5 text-sm">
          {calls.map((call, index) => (
            <li key={index} className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-medium">{TOOL_LABELS[call.name] ?? call.name}</span>
              <span className="text-muted-foreground">{toolInput(call)}</span>
              <Badge variant={call.error ? "outline" : "ok"}>{toolResult(call)}</Badge>
            </li>
          ))}
        </ol>
      )}
      {run.reason ? (
        <p className="mt-2 text-xs text-muted-foreground">Motivo: {run.reason}</p>
      ) : null}
      <p className="mt-3 font-heading text-sm font-semibold text-ok">Respuesta</p>
      {run.reply ? (
        <p className="mt-1 text-sm leading-snug whitespace-pre-wrap">{run.reply}</p>
      ) : (
        <p className="mt-1 text-sm text-muted-foreground">Sin respuesta en este turno.</p>
      )}
      <RawFold label="Detalle completo" text={JSON.stringify(run.steps)} />
    </article>
  );
}

function toolInput(call: DeskToolCallOut): string {
  const input = call.input;
  if (call.name === "record_field") {
    const field = String(input.field ?? "");
    return `${FIELD_LABELS[field] ?? field}: ${String(input.value ?? "")}`;
  }
  if (call.name === "record_practices" && Array.isArray(input.names)) {
    return input.names.map(String).join(", ");
  }
  if (call.name === "lookup_coverage") {
    return [input.insurer, input.practice].filter(Boolean).map(String).join(" · ");
  }
  if (call.name === "opening_hours") {
    return [input.sede, input.weekday].filter(Boolean).map(String).join(" · ") || "todas las sedes";
  }
  if (call.name === "hand_off") return String(input.reason ?? "");
  return "";
}

function toolResult(call: DeskToolCallOut): string {
  if (!call.error) return "ok";
  const code = call.result.error;
  return typeof code === "string" ? code.replaceAll("_", " ") : "error";
}

function HaikuPanel({ call }: { call: LlmCallOut }) {
  const empty = haikuEmptyCopy(call);
  const read = parseHaiku(call);
  return (
    <article>
      <p className="font-heading text-sm font-semibold text-patient">
        Agente · interpretación
      </p>
      {empty ? <p className="mt-2 text-sm text-muted-foreground">{empty}</p> : null}
      {read.intent || read.proposedAction ? (
        <div className="mt-3">
          {read.intent ? (
            <p className="font-heading text-xl font-semibold leading-tight">{haikuIntentLabel(read.intent)}</p>
          ) : null}
          {read.proposedAction ? (
            <p className="mt-1 text-sm text-muted-foreground">
              Propone: {haikuActionLabel(read.proposedAction)}
            </p>
          ) : null}
        </div>
      ) : null}
      {read.facts.length > 0 ? (
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          {read.facts.map(([label, value]) => (
            <span key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd>{value}</dd>
            </span>
          ))}
        </dl>
      ) : null}
      <RawFold label="JSON crudo" text={call.response} />
      <RawFold label="Prompt" text={call.prompt} />
    </article>
  );
}

function ComposePanel({ call }: { call?: LlmCallOut | null }) {
  const empty = composeEmptyCopy(call);
  const text = call ? composeReplyText(call) : null;
  return (
    <article>
      <p className="font-heading text-sm font-semibold text-ok">
        Agente · respuesta
      </p>
      {empty ? <p className="mt-2 text-sm text-muted-foreground">{empty}</p> : null}
      {text ? <p className="mt-2 text-sm leading-snug whitespace-pre-wrap">{text}</p> : null}
      <RawFold label="JSON crudo" text={call?.response} />
      <RawFold label="Prompt de redacción" text={call?.prompt} />
    </article>
  );
}

function RawFold({ label, text }: { label: string; text?: string | null }) {
  if (!text) return null;
  return (
    <details className="group/raw mt-3">
      <summary className="flex w-fit cursor-pointer list-none items-center gap-1 rounded-sm text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 [&::-webkit-details-marker]:hidden">
        <ChevronRightIcon aria-hidden className="size-3.5 transition-transform group-open/raw:rotate-90" />
        {label}
      </summary>
      <figure className="mt-2">
        <pre className="llm-debug-pre" tabIndex={0}>
          <code>{pretty(text)}</code>
        </pre>
      </figure>
    </details>
  );
}

function StatusChip({ engine, call }: { engine: "agent" | "Compose"; call: LlmCallOut }) {
  const variant = call.status === "error" ? "destructive" : call.status === "ok" ? "ok" : "outline";
  return <Badge variant={variant}>{chipLabel(engine, call)}</Badge>;
}

function chipLabel(engine: "agent" | "Compose", call: LlmCallOut): string {
  if (engine === "Compose") {
    if (call.status === "ok") return "Respuesta ok";
    if (call.status === "error") return "Respuesta error";
    return "Respuesta";
  }
  if (call.status === "ok") return "Agente ok";
  if (call.status === "skipped") return "Agente no leyó";
  if (call.status === "error") return "Agente error";
  return "Agente";
}

function composeEmptyCopy(call?: LlmCallOut | null): string | null {
  if (!call) return "Este turno no tuvo redacción de WhatsApp.";
  if (call.status === "error") {
    return "El agente no pudo redactar. El paciente se derivó; no quedó en silencio.";
  }
  if (!call.prompt && !call.response) return "No quedó prompt ni texto de la respuesta.";
  return null;
}

function composeReplyText(call: LlmCallOut): string | null {
  const parsed = parseObject(call.response);
  if (typeof parsed?.reply_text === "string" && parsed.reply_text.trim()) {
    return parsed.reply_text;
  }
  const raw = call.response?.trim();
  if (raw && !raw.startsWith("{") && !raw.startsWith("[")) return raw;
  return null;
}

function haikuEmptyCopy(call: LlmCallOut): string | null {
  if (call.status === "skipped") {
    if (call.reason === "injection") return "El agente no leyó este turno (texto bloqueado).";
    if (call.reason === "in_flight") return "El agente no leyó este turno (hay un proceso en curso).";
    if (call.reason === "not_wired") return "El agente no está activo en este entorno.";
    return "El agente no leyó este turno.";
  }
  if (call.status === "error") return "El agente no pudo leer el turno. La respuesta al paciente no depende de esto.";
  if (!call.prompt && !call.response) return "El agente no dejó prompt ni respuesta en este turno.";
  return null;
}

function haikuIntentLabel(id: string): string {
  return HAIKU_INTENT_LABELS[id] ?? id.replaceAll("_", " ");
}

function haikuActionLabel(id: string): string {
  return HAIKU_ACTION_LABELS[id] ?? id.replaceAll("_", " ");
}

function parseHaiku(call: LlmCallOut): {
  intent: string | null;
  proposedAction: string | null;
  facts: [string, string][];
} {
  const parsed = parseObject(call.response);
  const intent = typeof parsed?.intent === "string" ? parsed.intent : null;
  const proposedAction =
    typeof parsed?.proposed_action === "string" ? parsed.proposed_action : null;
  const entities =
    parsed?.entities && typeof parsed.entities === "object" && !Array.isArray(parsed.entities)
      ? (parsed.entities as Record<string, unknown>)
      : null;
  const facts: [string, string][] = [];
  if (entities) {
    const practices = Array.isArray(entities.practices)
      ? entities.practices.filter((item): item is string => typeof item === "string" && item.trim() !== "")
      : [];
    if (practices.length) facts.push(["Estudios", practices.join(", ")]);
    if (typeof entities.sede_mention === "string" && entities.sede_mention) {
      facts.push(["Sede", entities.sede_mention]);
    }
    if (typeof entities.insurer_mention === "string" && entities.insurer_mention) {
      facts.push(["Cobertura", entities.insurer_mention]);
    }
    if (typeof entities.dni_candidate === "string" && entities.dni_candidate) {
      facts.push(["DNI", "[num]"]);
    }
    if (typeof entities.has_order === "boolean") {
      facts.push(["Tiene orden", yesNo(entities.has_order)]);
    }
    if (typeof entities.particular === "boolean") {
      facts.push(["Particular", yesNo(entities.particular)]);
    }
    if (entities.correction === true) facts.push(["Corrección", yesNo(true)]);
  }
  return { intent, proposedAction, facts };
}

function parseObject(text?: string | null): Record<string, unknown> | null {
  if (!text) return null;
  try {
    const value: unknown = JSON.parse(text);
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return value as Record<string, unknown>;
    }
  } catch {
    return null;
  }
  return null;
}

function clip(text: string, max: number): string {
  if (text.length <= max) return text;
  return `${text.slice(0, max - 1)}…`;
}

function pretty(text: string): string {
  const trimmed = text.trim();
  if ((trimmed.startsWith("{") && trimmed.endsWith("}")) || (trimmed.startsWith("[") && trimmed.endsWith("]"))) {
    try {
      return JSON.stringify(JSON.parse(trimmed), null, 2);
    } catch {
      return text;
    }
  }
  return text;
}
