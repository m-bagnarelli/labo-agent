import { useEffect, useRef, useState } from "react";

import type { LlmCallOut, LlmTurnOut } from "../lib/types";
import { formatClock } from "../lib/time";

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
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    dialog.setAttribute("closedby", "any");
    if ("closedBy" in HTMLDialogElement.prototype) return undefined;
    const onClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) dialog.close();
    };
    dialog.addEventListener("click", onClick);
    return () => dialog.removeEventListener("click", onClick);
  }, []);

  const countLabel =
    turns.length === 0
      ? "Todavía no hay un turno de texto con Haiku en este hilo."
      : turns.length === 1
        ? "1 turno en este hilo"
        : `${turns.length} turnos en este hilo`;

  return (
    <section className="border-b border-(--line) px-4 py-4">
      <h3 className="font-sans text-sm font-semibold">Haiku</h3>
      <p className="mt-1 text-xs text-(--text-muted)">
        Interpretación y respuesta al paciente de cada turno.
      </p>
      <p className="mt-2 text-xs text-(--text-muted)">{countLabel}</p>
      <button
        type="button"
        className="mt-3 rounded-md border border-(--line-strong) bg-(--bg-raised) px-3 py-1.5 text-sm font-medium hover:bg-(--bg-hover)"
        onClick={() => setOpen(true)}
      >
        Ver Haiku
      </button>
      <dialog
        ref={dialogRef}
        aria-labelledby="llm-debug-title"
        className="llm-debug-dialog"
        onClose={() => setOpen(false)}
      >
        <div className="flex min-h-0 flex-1 flex-col">
          <header className="flex shrink-0 items-start justify-between gap-4 border-b border-(--line) px-5 py-4">
            <div>
              <h2 id="llm-debug-title" className="font-sans text-lg font-semibold">
                Haiku y respuesta
              </h2>
              <p className="mt-1 text-xs text-(--text-muted)">
                Turnos más nuevos primero. Dos llamadas: interpretación y redacción del WhatsApp.
              </p>
            </div>
            <form method="dialog">
              <button
                type="submit"
                value="close"
                className="rounded-md border border-(--line-strong) px-3 py-1.5 text-sm hover:bg-(--bg-hover)"
              >
                Cerrar
              </button>
            </form>
          </header>
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">
            {turns.length === 0 ? (
              <p className="text-sm text-(--text-muted)">
                Todavía no hay un turno de texto con Haiku en este hilo.
              </p>
            ) : (
              <ol className="space-y-3">
                {turns.map((turn, index) => (
                  <TurnCard key={turn.id} turn={turn} startOpen={index === 0} />
                ))}
              </ol>
            )}
          </div>
        </div>
      </dialog>
    </section>
  );
}

function TurnCard({ turn, startOpen }: { turn: LlmTurnOut; startOpen: boolean }) {
  const [expanded, setExpanded] = useState(startOpen);
  const excerpt = turn.patient_text?.trim() || "turno de texto";
  return (
    <li>
      <details
        className="llm-debug-turn rounded-md border border-(--line) bg-(--bg)"
        open={expanded}
        onToggle={(event) => setExpanded(event.currentTarget.open)}
      >
        <summary className="cursor-pointer px-4 py-3">
          <span className="block font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">
            {formatClock(turn.created_at)}
          </span>
          <span className="mt-1 block text-sm leading-snug">{clip(excerpt, 140)}</span>
          <span className="mt-2 flex flex-wrap gap-1.5">
            <StatusChip engine="Haiku" call={turn.haiku} />
            {turn.haiku_render ? <StatusChip engine="Compose" call={turn.haiku_render} /> : null}
          </span>
        </summary>
        <div className="llm-debug-calls border-t border-(--line) px-4 py-4">
          <HaikuPanel call={turn.haiku} />
          <ComposePanel call={turn.haiku_render} />
        </div>
      </details>
    </li>
  );
}

function HaikuPanel({ call }: { call: LlmCallOut }) {
  const empty = haikuEmptyCopy(call);
  const read = parseHaiku(call);
  return (
    <article>
      <h3 className="font-mono text-[10px] font-medium uppercase tracking-[0.16em] text-(--patient)">
        Haiku · interpretación
      </h3>
      {empty ? <p className="mt-2 text-sm text-(--text-muted)">{empty}</p> : null}
      {read.intent || read.proposedAction ? (
        <div className="mt-3">
          {read.intent ? (
            <p className="font-sans text-xl font-semibold leading-tight">{haikuIntentLabel(read.intent)}</p>
          ) : null}
          {read.proposedAction ? (
            <p className="mt-1 text-sm text-(--text-muted)">
              Propone: {haikuActionLabel(read.proposedAction)}
            </p>
          ) : null}
        </div>
      ) : null}
      {read.facts.length > 0 ? (
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          {read.facts.map(([label, value]) => (
            <span key={label} className="contents">
              <dt className="text-(--text-faint)">{label}</dt>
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
      <h3 className="font-mono text-[10px] font-medium uppercase tracking-[0.16em] text-(--ok)">
        Haiku · respuesta
      </h3>
      {empty ? <p className="mt-2 text-sm text-(--text-muted)">{empty}</p> : null}
      {text ? <p className="mt-2 text-sm leading-snug whitespace-pre-wrap">{text}</p> : null}
      <RawFold label="JSON crudo" text={call?.response} />
      <RawFold label="Prompt de redacción" text={call?.prompt} />
    </article>
  );
}

function RawFold({ label, text }: { label: string; text?: string | null }) {
  if (!text) return null;
  return (
    <details className="mt-3">
      <summary className="cursor-pointer text-xs text-(--text-muted)">{label}</summary>
      <figure className="mt-2">
        <pre className="llm-debug-pre" tabIndex={0}>
          <code>{pretty(text)}</code>
        </pre>
      </figure>
    </details>
  );
}

function StatusChip({ engine, call }: { engine: "Haiku" | "Compose"; call: LlmCallOut }) {
  return (
    <span className="rounded border border-(--line-strong) px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-(--text-muted)">
      {chipLabel(engine, call)}
    </span>
  );
}

function chipLabel(engine: "Haiku" | "Compose", call: LlmCallOut): string {
  if (engine === "Compose") {
    if (call.status === "ok") return "Respuesta ok";
    if (call.status === "error") return "Respuesta error";
    return "Respuesta";
  }
  if (call.status === "ok") return "Haiku ok";
  if (call.status === "skipped") return "Haiku no leyó";
  if (call.status === "error") return "Haiku error";
  return "Haiku";
}

function composeEmptyCopy(call?: LlmCallOut | null): string | null {
  if (!call) return "Este turno no tuvo redacción de WhatsApp.";
  if (call.status === "error") {
    return "Haiku no pudo redactar. El paciente se derivó; no quedó en silencio.";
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
    if (call.reason === "injection") return "Haiku no leyó este turno (texto bloqueado).";
    if (call.reason === "in_flight") return "Haiku no leyó este turno (hay un proceso en curso).";
    if (call.reason === "not_wired") return "Haiku no está activo en este entorno.";
    return "Haiku no leyó este turno.";
  }
  if (call.status === "error") return "Haiku no pudo leer el turno. La respuesta al paciente no depende de esto.";
  if (!call.prompt && !call.response) return "Haiku no dejó prompt ni respuesta en este turno.";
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
      facts.push(["Tiene orden", entities.has_order ? "sí" : "no"]);
    }
    if (typeof entities.particular === "boolean") {
      facts.push(["Particular", entities.particular ? "sí" : "no"]);
    }
    if (entities.correction === true) facts.push(["Corrección", "sí"]);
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
