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
      ? "Todavía no hay un turno de texto con Haiku o Jev en este hilo."
      : turns.length === 1
        ? "1 turno en este hilo"
        : `${turns.length} turnos en este hilo`;

  return (
    <section className="border-b border-(--line) px-4 py-4">
      <h3 className="font-sans text-sm font-semibold">Haiku y Jev</h3>
      <p className="mt-1 text-xs text-(--text-muted)">
        Interpretación, respuesta al paciente y Jev (shadow) de cada turno. Jev no decide nada.
      </p>
      <p className="mt-2 text-xs text-(--text-muted)">{countLabel}</p>
      <button
        type="button"
        className="mt-3 rounded-md border border-(--line-strong) bg-(--bg-raised) px-3 py-1.5 text-sm font-medium hover:bg-(--bg-hover)"
        onClick={() => setOpen(true)}
      >
        Ver Haiku y Jev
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
                Haiku, respuesta y Jev
              </h2>
              <p className="mt-1 text-xs text-(--text-muted)">
                Turnos más nuevos primero. Tres llamadas: interpretación, redacción del WhatsApp,
                Jev en shadow.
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
                Todavía no hay un turno de texto con Haiku o Jev en este hilo.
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
            <StatusChip engine="Jev" call={turn.jev} />
          </span>
        </summary>
        <div className="llm-debug-calls border-t border-(--line) px-4 py-4">
          <HaikuPanel call={turn.haiku} />
          <ComposePanel call={turn.haiku_render} />
          <JevPanel call={turn.jev} />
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

function JevPanel({ call }: { call: LlmCallOut }) {
  const empty = jevEmptyCopy(call);
  const scores = parseJev(call);
  return (
    <article className="jev-panel">
      <h3 className="font-mono text-[10px] font-medium uppercase tracking-[0.16em] text-(--human)">
        Jev · shadow
      </h3>
      {empty ? <p className="mt-2 text-sm text-(--text-muted)">{empty}</p> : null}
      {scores.confidence != null ? (
        <dl className="jev-score-meta">
          <div>
            <dt>Confianza</dt>
            <dd className="tabular font-mono">{formatPct(scores.confidence)}</dd>
          </div>
        </dl>
      ) : null}
      {scores.rows.length > 0 ? (
        <table className="jev-score-rows">
          <caption>Choice</caption>
          <thead>
            <tr>
              <th scope="col">
                <span className="sr-only">Opción</span>
              </th>
              <th scope="col">
                <span className="sr-only">Distribución</span>
              </th>
              <th scope="col">%</th>
            </tr>
          </thead>
          <tbody>
            {scores.rows.map((row) => {
              const winner = row.id === scores.choice;
              const unit = asUnitProbability(row.p);
              return (
                <tr
                  key={row.id}
                  className={winner ? "is-winner" : undefined}
                  aria-current={winner ? "true" : undefined}
                >
                  <th scope="row">
                    {row.label}
                    {winner ? <span className="sr-only"> ganadora</span> : null}
                  </th>
                  <td>
                    <span className="jev-score-bar" aria-hidden="true">
                      <span style={{ inlineSize: `${unit * 100}%` }} />
                    </span>
                  </td>
                  <td className="tabular font-mono">{formatPct(row.p)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : null}
      <RawFold label="JSON crudo" text={jevRawJson(call)} />
      <RawFold label="Prompt" text={call.prompt} />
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

function StatusChip({ engine, call }: { engine: "Haiku" | "Jev" | "Compose"; call: LlmCallOut }) {
  return (
    <span className="rounded border border-(--line-strong) px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-(--text-muted)">
      {chipLabel(engine, call)}
    </span>
  );
}

function chipLabel(engine: "Haiku" | "Jev" | "Compose", call: LlmCallOut): string {
  if (engine === "Jev") {
    if (call.status === "ok") return "Jev ok";
    if (call.status === "pending") return "Jev pendiente";
    if (call.status === "timeout") return "Jev timeout";
    if (call.status === "disabled") return "Jev inactivo";
    if (call.status === "error") return "Jev error";
    return "Jev";
  }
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

function jevEmptyCopy(call: LlmCallOut): string | null {
  if (call.status === "pending") {
    return "Jev todavía no registró este turno (shadow). El hilo se refresca solo.";
  }
  if (call.status === "timeout") {
    return "Jev no contestó a tiempo. El paciente ya recibió respuesta; Jev no decide nada.";
  }
  if (call.status === "disabled") {
    return "Jev no está activo en este entorno.";
  }
  if (call.status === "error") {
    return "Jev falló al clasificar (shadow). No afecta la respuesta.";
  }
  if (call.status === "skipped") {
    return "Jev no corrió en este turno.";
  }
  if (!call.prompt && !call.response && !call.choice) return "Jev no dejó prompt ni respuesta en este turno.";
  return null;
}

/** Choice ids as title case with spaces: `horarios_request` → Horarios Request. */
function choiceRowLabel(id: string): string {
  return id
    .split("_")
    .filter((part) => part.length > 0)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
    .join(" ");
}

function haikuIntentLabel(id: string): string {
  return HAIKU_INTENT_LABELS[id] ?? id.replaceAll("_", " ");
}

function haikuActionLabel(id: string): string {
  return HAIKU_ACTION_LABELS[id] ?? id.replaceAll("_", " ");
}

function formatPct(value: number): string {
  const pct = Math.round(asUnitProbability(value) * 100);
  if (pct === 0 && value > 0) return "<1%";
  return `${pct}%`;
}

function asUnitProbability(value: number): number {
  if (value > 1 && value <= 100) return value / 100;
  if (value < 0) return 0;
  if (value > 1) return 1;
  return value;
}

function parseJev(call: LlmCallOut): {
  choice: string | null;
  confidence: number | null;
  rows: { id: string; label: string; p: number }[];
} {
  const parsed = parseObject(call.response?.includes("[num]") ? null : call.response);
  const choice =
    (typeof call.choice === "string" && call.choice) ||
    (typeof parsed?.choice === "string" && parsed.choice) ||
    null;
  const confidence = asNumber(call.confidence) ?? asNumber(parsed?.confidence);
  const found = mergeProbabilityMaps(asNumberMap(parsed?.probabilities), asNumberMap(call.probabilities));
  const asked = choiceIdsFromPrompt(call.prompt);
  const hasScores =
    asked.length > 0 || Object.keys(found).length > 0 || choice != null || confidence != null || call.status === "ok";
  if (!hasScores) {
    return { choice, confidence, rows: [] };
  }
  const ids = asked.length > 0 ? [...new Set([...asked, ...Object.keys(found)])] : Object.keys(found);
  if (ids.length === 0 && choice) ids.push(choice);
  const catalogIndex = new Map<string, number>(asked.map((id, index) => [id, index]));
  const rows = ids
    .map((id) => ({
      id,
      label: choiceRowLabel(id),
      p: found[id] ?? 0,
    }))
    .sort(
      (a, b) =>
        b.p - a.p ||
        (catalogIndex.get(a.id) ?? 99) - (catalogIndex.get(b.id) ?? 99) ||
        a.label.localeCompare(b.label, "en"),
    );
  return { choice, confidence, rows };
}

function jevRawJson(call: LlmCallOut): string | null {
  const stored = call.response?.includes("[num]") ? null : call.response;
  if (stored) return stored;
  const probabilities = asNumberMap(call.probabilities);
  if (!call.choice && call.confidence == null && Object.keys(probabilities).length === 0) {
    return null;
  }
  return JSON.stringify(
    {
      choice: call.choice ?? null,
      probabilities,
      confidence: call.confidence ?? null,
    },
    null,
    2,
  );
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

function asNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "" && !value.includes("[num]")) {
    const n = Number(value);
    if (Number.isFinite(n)) return n;
  }
  return null;
}

function asNumberMap(value: unknown): Record<string, number> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const out: Record<string, number> = {};
  for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
    const n = asNumber(item);
    if (n != null) out[key] = n;
  }
  return out;
}

function mergeProbabilityMaps(
  a: Record<string, number>,
  b: Record<string, number>,
): Record<string, number> {
  const aKeys = Object.keys(a).length;
  const bKeys = Object.keys(b).length;
  if (bKeys > aKeys) return { ...a, ...b };
  if (aKeys > bKeys) return { ...b, ...a };
  return { ...a, ...b };
}

function choiceIdsFromPrompt(prompt?: string | null): string[] {
  const parsed = parseObject(prompt);
  const questions = parsed?.questions;
  if (!questions || typeof questions !== "object" || Array.isArray(questions)) return [];
  const intent = (questions as Record<string, unknown>).intent;
  if (!intent || typeof intent !== "object" || Array.isArray(intent)) return [];
  const criteria = (intent as Record<string, unknown>).criteria;
  if (!criteria || typeof criteria !== "object" || Array.isArray(criteria)) return [];
  return Object.keys(criteria);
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
