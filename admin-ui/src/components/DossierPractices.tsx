import { useState, type FormEvent } from "react";

import type { AdminClient, NomenRow, PendingPractice, PracticeChoice } from "../lib/types";
import { NomenPicker } from "./NomenPicker";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldLabel, FieldSet } from "@/components/ui/field";

type Props = {
  conversationId: string;
  practices: PendingPractice[];
  client: AdminClient;
  busy: boolean;
  /** Resolves whether it was applied (the caller shows what happens next). */
  onSubmit: (choices: PracticeChoice[], removed: string[], remember: string[]) => Promise<boolean>;
};

/** A line's choice: its LabWin practices (one or several), or taking the line off the request. */
type LineChoice = NomenRow[] | "remove";

/**
 * Pick the LabWin practices of each line the bot could not resolve — one, or several for a study LabWin loads as
 * several (ADR 0079) — or remove a line that names no study of its own; the bot then resumes (ADR 0073).
 */
export function DossierPractices({ conversationId, practices, client, busy, onSubmit }: Props) {
  const [chosen, setChosen] = useState<Record<string, LineChoice>>({});
  const [remember, setRemember] = useState<Record<string, boolean>>({});
  const pending = practices.filter((p) => {
    const choice = chosen[p.as_written];
    return !(choice === "remove" || (choice !== undefined && choice.length > 0));
  }).length;
  const ready = pending === 0;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ready) return;
    const picked = practices.flatMap((p) => {
      const choice = chosen[p.as_written];
      return choice && choice !== "remove"
        ? [{ as_written: p.as_written, abrevs: choice.map((row) => row.abbreviation) }]
        : [];
    });
    const done = await onSubmit(
      picked,
      practices.filter((p) => chosen[p.as_written] === "remove").map((p) => p.as_written),
      picked.filter((p) => remember[p.as_written]).map((p) => p.as_written),
    );
    if (done) {
      setChosen({});
      setRemember({});
    }
  };

  return (
    <section
      aria-labelledby="choose-practices-title"
      className="m-3 grid gap-3 rounded-lg border border-human/30 bg-human/5 p-3.5 dark:bg-human/10"
    >
      <header className="grid gap-1">
        <h3 id="choose-practices-title" className="text-sm font-semibold">
          {practices.length === 1 ? "Elegí la práctica" : "Elegí las prácticas"}
        </h3>
        <p className="text-xs text-pretty text-muted-foreground">
          El bot no supo a qué práctica de LabWin corresponden estos estudios. Después sigue con el paciente.
        </p>
      </header>
      <form onSubmit={(event) => void submit(event)} className="grid gap-3">
        {practices.map((practice, index) => (
          <PracticeLine
            key={practice.as_written}
            index={index}
            conversationId={conversationId}
            practice={practice}
            client={client}
            value={chosen[practice.as_written] ?? null}
            onChoose={(choice) => setChosen((current) => ({ ...current, [practice.as_written]: choice }))}
            remember={Boolean(remember[practice.as_written])}
            onRemember={(on) => setRemember((current) => ({ ...current, [practice.as_written]: on }))}
          />
        ))}
        <Button type="submit" disabled={!ready || busy}>
          {ready ? "Continuar con el paciente" : pendingLabel(pending)}
        </Button>
      </form>
    </section>
  );
}

type LineProps = {
  index: number;
  conversationId: string;
  practice: PendingPractice;
  client: AdminClient;
  value: LineChoice | null;
  onChoose: (choice: LineChoice) => void;
  remember: boolean;
  onRemember: (on: boolean) => void;
};

function PracticeLine({ index, conversationId, practice, client, value, onChoose, remember, onRemember }: LineProps) {
  const prefix = `practice-${index}`;
  const titleId = `${prefix}-title`;
  const removed = value === "remove";
  const rows = value && value !== "remove" ? value : [];

  return (
    <FieldSet aria-labelledby={titleId} className="grid gap-2 rounded-md border bg-card p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p id={titleId} className={removed ? "text-sm text-muted-foreground line-through" : "text-sm font-medium"}>
            {practice.as_written}
          </p>
          <p className="text-xs text-muted-foreground">
            {removed ? "Quitada" : practice.status === "ambiguous" ? "Varias posibles" : "No está en el nomenclador"}
          </p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="xs"
          className="shrink-0 text-muted-foreground"
          aria-label={removed ? `Volver a poner «${practice.as_written}»` : `Quitar «${practice.as_written}»`}
          onClick={() => onChoose(removed ? [] : "remove")}
        >
          {removed ? "Deshacer" : "Quitar"}
        </Button>
      </div>
      {removed ? null : (
        <>
          <NomenPicker
            idPrefix={prefix}
            candidates={practice.candidates}
            search={(q) => client.searchNomen(conversationId, q)}
            selected={rows}
            onChange={onChoose}
          />
          {rows.length > 0 ? (
            <Field orientation="horizontal">
              <Checkbox
                id={`${prefix}-remember`}
                checked={remember}
                onCheckedChange={(checked) => onRemember(checked === true)}
              />
              <FieldLabel htmlFor={`${prefix}-remember`} className="text-xs font-normal text-muted-foreground">
                Guardar como sinónimo para próximas órdenes (todos los laboratorios)
              </FieldLabel>
            </Field>
          ) : null}
        </>
      )}
    </FieldSet>
  );
}

function pendingLabel(pending: number): string {
  return pending === 1 ? "Falta 1 renglón" : `Faltan ${pending} renglones`;
}
