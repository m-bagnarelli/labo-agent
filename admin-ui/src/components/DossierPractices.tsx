import { useState, type FormEvent } from "react";

import type { AdminClient, NomenRow, PendingPractice, PracticeChoice } from "../lib/types";
import { NomenPicker } from "./NomenPicker";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";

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
  const ready = practices.every((p) => {
    const choice = chosen[p.as_written];
    return choice === "remove" || (choice !== undefined && choice.length > 0);
  });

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
    <section aria-label="Resolver prácticas" className="grid gap-3 px-4 py-4">
      <header className="grid gap-1">
        <h3 className="text-sm font-semibold">Resolver prácticas</h3>
        <p className="text-xs text-muted-foreground">
          Marcá la práctica de LabWin de cada renglón (o varias, si LabWin lo carga así), o quitalo si no es un estudio
          aparte. Después el bot sigue con el paciente: pide lo que falte y le muestra el resumen para confirmar.
        </p>
      </header>
      <form onSubmit={(event) => void submit(event)} className="grid gap-4">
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
          Continuar con estas prácticas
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
  const removed = value === "remove";
  const rows = value && value !== "remove" ? value : [];

  return (
    <FieldSet className="grid gap-2 rounded-lg border p-3">
      <FieldLegend variant="label" className="flex flex-wrap items-center gap-2">
        «{practice.as_written}»
        <Badge variant="secondary">
          {practice.status === "ambiguous" ? "Varias prácticas" : "No está en el nomenclador"}
        </Badge>
      </FieldLegend>
      {removed ? null : (
        <NomenPicker
          idPrefix={prefix}
          candidates={practice.candidates}
          search={(q) => client.searchNomen(conversationId, q)}
          selected={rows}
          onChange={onChoose}
        />
      )}
      <Field orientation="horizontal">
        <Checkbox
          id={`${prefix}-remove`}
          checked={removed}
          onCheckedChange={(checked) => onChoose(checked === true ? "remove" : [])}
        />
        <FieldLabel htmlFor={`${prefix}-remove`} className="font-normal">
          Quitar
        </FieldLabel>
      </Field>
      {removed ? null : (
        <Field orientation="horizontal">
          <Checkbox
            id={`${prefix}-remember`}
            checked={remember}
            onCheckedChange={(checked) => onRemember(checked === true)}
          />
          <FieldLabel htmlFor={`${prefix}-remember`} className="font-normal">
            Usar siempre {rows.length > 1 ? "estas" : "esta"} para «{practice.as_written}»
          </FieldLabel>
        </Field>
      )}
    </FieldSet>
  );
}
