import { useState, type FormEvent } from "react";
import { SearchIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import type { AdminClient, NomenRow, PendingPractice, PracticeChoice } from "../lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";

type Props = {
  conversationId: string;
  practices: PendingPractice[];
  client: AdminClient;
  busy: boolean;
  /** Resolves whether it was applied (the caller shows what happens next). */
  onSubmit: (choices: PracticeChoice[], remember: string[]) => Promise<boolean>;
};

/** Pick one LabWin practice per line the bot could not resolve; the bot then resumes (ADR 0072). */
export function DossierPractices({ conversationId, practices, client, busy, onSubmit }: Props) {
  const [chosen, setChosen] = useState<Record<string, NomenRow>>({});
  const [remember, setRemember] = useState<Record<string, boolean>>({});
  const ready = practices.every((p) => chosen[p.as_written]);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ready) return;
    const done = await onSubmit(
      practices.map((p) => ({ as_written: p.as_written, abrev: chosen[p.as_written]?.abbreviation ?? "" })),
      practices.filter((p) => remember[p.as_written]).map((p) => p.as_written),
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
          Elegí la práctica de LabWin de cada renglón. Después el bot sigue con el paciente: pide lo que falte y
          le muestra el resumen para confirmar.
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
            onChoose={(row) => setChosen((current) => ({ ...current, [practice.as_written]: row }))}
            remember={Boolean(remember[practice.as_written])}
            onRemember={(on) => setRemember((current) => ({ ...current, [practice.as_written]: on }))}
          />
        ))}
        <p className="text-xs text-muted-foreground">
          Si un renglón no se resuelve con una sola práctica (por ejemplo «TSH-T3-T4»), cargá la orden a mano y usá
          «Finalizar».
        </p>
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
  value: NomenRow | null;
  onChoose: (row: NomenRow) => void;
  remember: boolean;
  onRemember: (on: boolean) => void;
};

function PracticeLine({
  index,
  conversationId,
  practice,
  client,
  value,
  onChoose,
  remember,
  onRemember,
}: LineProps) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<NomenRow[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [failed, setFailed] = useState(false);
  const options = [...practice.candidates, ...(found ?? [])].filter(
    (row, i, all) => all.findIndex((other) => other.abbreviation === row.abbreviation) === i,
  );
  const prefix = `practice-${index}`;

  const search = async () => {
    const q = query.trim();
    if (!q) return;
    setSearching(true);
    setFailed(false);
    try {
      setFound(await client.searchNomen(conversationId, q));
    } catch (err) {
      if (!isAbortError(err)) setFailed(true);
    } finally {
      setSearching(false);
    }
  };

  return (
    <FieldSet className="grid gap-2 rounded-lg border p-3">
      <FieldLegend variant="label" className="flex flex-wrap items-center gap-2">
        «{practice.as_written}»
        <Badge variant="secondary">
          {practice.status === "ambiguous" ? "Varias prácticas" : "No está en el nomenclador"}
        </Badge>
      </FieldLegend>
      {options.length > 0 ? (
        <RadioGroup
          value={value?.abbreviation ?? ""}
          onValueChange={(abbreviation) => {
            const row = options.find((option) => option.abbreviation === abbreviation);
            if (row) onChoose(row);
          }}
          className="max-h-56 gap-1 overflow-y-auto"
        >
          {options.map((row, i) => (
            <Field key={row.abbreviation} orientation="horizontal">
              <RadioGroupItem value={row.abbreviation} id={`${prefix}-option-${i}`} />
              <FieldLabel htmlFor={`${prefix}-option-${i}`} className="font-normal">
                {row.name} <span className="font-mono text-xs text-muted-foreground">{row.abbreviation}</span>
              </FieldLabel>
            </Field>
          ))}
        </RadioGroup>
      ) : null}
      <Field>
        <FieldLabel htmlFor={`${prefix}-search`} className="sr-only">
          Buscar otra práctica
        </FieldLabel>
        <InputGroup>
          <InputGroupInput
            id={`${prefix}-search`}
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void search();
              }
            }}
            placeholder="Buscar otra en el nomenclador"
            autoComplete="off"
          />
          <InputGroupAddon align="inline-start">
            <SearchIcon />
          </InputGroupAddon>
          <InputGroupAddon align="inline-end">
            <InputGroupButton type="button" disabled={searching || !query.trim()} onClick={() => void search()}>
              Buscar
            </InputGroupButton>
          </InputGroupAddon>
        </InputGroup>
        {failed ? <FieldDescription className="text-destructive">No se pudo buscar.</FieldDescription> : null}
        {found !== null && found.length === 0 ? <FieldDescription>Sin resultados.</FieldDescription> : null}
      </Field>
      <Field orientation="horizontal">
        <Checkbox
          id={`${prefix}-remember`}
          checked={remember}
          onCheckedChange={(checked) => onRemember(checked === true)}
        />
        <FieldLabel htmlFor={`${prefix}-remember`} className="font-normal">
          Usar siempre esta para «{practice.as_written}»
        </FieldLabel>
      </Field>
    </FieldSet>
  );
}
