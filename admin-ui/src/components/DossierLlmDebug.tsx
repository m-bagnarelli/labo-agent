import { useEffect, useRef } from "react";

import type { LlmCallOut, LlmTurnOut } from "../lib/types";
import { formatClock } from "../lib/time";

type Props = {
  turns: LlmTurnOut[];
};

export function DossierLlmDebug({ turns }: Props) {
  return (
    <section className="llm-debug border-b border-(--line) px-4 py-4">
      <h3 className="font-sans text-sm font-semibold">Haiku y Jev</h3>
      <p className="mt-1 text-xs text-(--text-muted)">
        Prompt y respuesta de cada turno de este hilo. Jev está en shadow: no decide nada.
      </p>
      {turns.length === 0 ? (
        <p className="mt-3 text-sm text-(--text-muted)">
          Todavía no hay un turno de texto con Haiku o Jev en este hilo.
        </p>
      ) : (
        <ol className="mt-3 space-y-2">
          {turns.map((turn, index) => (
            <TurnCard key={turn.id} turn={turn} open={index === 0} />
          ))}
        </ol>
      )}
    </section>
  );
}

function TurnCard({ turn, open }: { turn: LlmTurnOut; open: boolean }) {
  const detailsRef = useRef<HTMLDetailsElement>(null);
  const startOpen = useRef(open);
  useEffect(() => {
    if (detailsRef.current && startOpen.current) {
      detailsRef.current.open = true;
    }
  }, []);
  const excerpt = turn.patient_text?.trim() || "turno de texto";
  return (
    <li>
      <details ref={detailsRef} className="llm-debug-turn rounded-md border border-(--line) bg-(--bg-raised)">
        <summary className="cursor-pointer px-3 py-2">
          <span className="block font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">
            {formatClock(turn.created_at)}
          </span>
          <span className="mt-1 block text-sm leading-snug">{clip(excerpt, 90)}</span>
          <span className="mt-2 flex flex-wrap gap-1.5">
            <StatusChip engine="Haiku" call={turn.haiku} />
            <StatusChip engine="Jev" call={turn.jev} />
          </span>
        </summary>
        <div className="space-y-3 border-t border-(--line) px-3 py-3">
          <EngineBlock
            engine="Haiku"
            call={turn.haiku}
            extra={turn.haiku_render}
            empty={haikuEmptyCopy(turn.haiku)}
          />
          <EngineBlock engine="Jev" call={turn.jev} empty={jevEmptyCopy(turn.jev)} />
        </div>
      </details>
    </li>
  );
}

function EngineBlock({
  engine,
  call,
  extra,
  empty,
}: {
  engine: "Haiku" | "Jev";
  call: LlmCallOut;
  extra?: LlmCallOut | null;
  empty: string | null;
}) {
  const tone = engine === "Haiku" ? "text-(--patient)" : "text-(--human)";
  return (
    <article>
      <h4 className={`font-mono text-[10px] font-medium uppercase tracking-[0.16em] ${tone}`}>{engine}</h4>
      {empty ? <p className="mt-1 text-xs text-(--text-muted)">{empty}</p> : null}
      {call.prompt || call.response ? (
        <dl className="mt-2 space-y-2">
          <DebugFigure caption="Prompt" text={call.prompt} />
          <DebugFigure caption="Respuesta" text={call.response} />
        </dl>
      ) : null}
      {extra && (extra.prompt || extra.response) ? (
        <div className="mt-3">
          <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">
            Haiku · redacción
          </p>
          <dl className="mt-2 space-y-2">
            <DebugFigure caption="Prompt" text={extra.prompt} />
            <DebugFigure caption="Respuesta" text={extra.response} />
          </dl>
        </div>
      ) : null}
      {call.choice ? (
        <p className="mt-2 font-mono text-[11px] text-(--text-muted)">
          choice {call.choice}
          {typeof call.confidence === "number" ? ` · ${call.confidence.toFixed(2)}` : ""}
        </p>
      ) : null}
    </article>
  );
}

function DebugFigure({ caption, text }: { caption: string; text?: string | null }) {
  if (!text) return null;
  return (
    <div>
      <dt className="font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">{caption}</dt>
      <dd className="mt-1">
        <figure>
          <pre className="llm-debug-pre" tabIndex={0}>
            <code>{pretty(text)}</code>
          </pre>
        </figure>
      </dd>
    </div>
  );
}

function StatusChip({ engine, call }: { engine: "Haiku" | "Jev"; call: LlmCallOut }) {
  const label = chipLabel(engine, call);
  return (
    <span className="rounded border border-(--line-strong) px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-(--text-muted)">
      {label}
    </span>
  );
}

function chipLabel(engine: "Haiku" | "Jev", call: LlmCallOut): string {
  if (engine === "Jev") {
    if (call.status === "ok") return "Jev ok";
    if (call.status === "pending") return "Jev pendiente";
    if (call.status === "timeout") return "Jev timeout";
    if (call.status === "disabled") return "Jev inactivo";
    if (call.status === "error") return "Jev error";
    return "Jev";
  }
  if (call.status === "ok") return "Haiku ok";
  if (call.status === "skipped") return "Haiku no leyó";
  if (call.status === "error") return "Haiku error";
  return "Haiku";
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
  if (!call.prompt && !call.response) return "Jev no dejó prompt ni respuesta en este turno.";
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
