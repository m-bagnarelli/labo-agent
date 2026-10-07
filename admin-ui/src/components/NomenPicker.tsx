import { useState } from "react";
import { PlusIcon, SearchIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import type { NomenRow } from "../lib/types";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";

type Props = {
  /** Unique per page: ids of the checkboxes and the search box. */
  idPrefix: string;
  /** Offered before any search (the candidates the bot found). */
  candidates?: NomenRow[];
  search: (q: string) => Promise<NomenRow[]>;
  selected: NomenRow[];
  onChange: (rows: NomenRow[]) => void;
};

/**
 * Pick one LabWin practice or several: a study LabWin loads as several practices («UROCULTIVO» → RDC + TIP + ATB,
 * ADR 0079). Candidates first, then whatever the search finds; what is ticked stays listed. The search stays folded
 * behind «Buscar otra práctica» while there are candidates to tick.
 */
export function NomenPicker({ idPrefix, candidates = [], search, selected, onChange }: Props) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<NomenRow[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [failed, setFailed] = useState(false);
  const [searchOpen, setSearchOpen] = useState(candidates.length === 0);
  const options = [...candidates, ...selected, ...(found ?? [])].filter(
    (row, i, all) => all.findIndex((other) => other.abbreviation === row.abbreviation) === i,
  );
  const ticked = new Set(selected.map((row) => row.abbreviation));

  const toggle = (row: NomenRow, on: boolean) => {
    const rest = selected.filter((other) => other.abbreviation !== row.abbreviation);
    onChange(on ? [...rest, row] : rest);
  };

  const run = async () => {
    const q = query.trim();
    if (!q) return;
    setSearching(true);
    setFailed(false);
    try {
      setFound(await search(q));
    } catch (err) {
      if (!isAbortError(err)) setFailed(true);
    } finally {
      setSearching(false);
    }
  };

  return (
    <div className="grid gap-2">
      {options.length > 0 ? (
        <div className="grid max-h-56 gap-1 overflow-y-auto">
          {options.map((row, i) => (
            <Field key={row.abbreviation} orientation="horizontal">
              <Checkbox
                id={`${idPrefix}-option-${i}`}
                checked={ticked.has(row.abbreviation)}
                onCheckedChange={(checked) => toggle(row, checked === true)}
              />
              <FieldLabel htmlFor={`${idPrefix}-option-${i}`} className="flex w-full justify-between gap-2 font-normal">
                <span className="min-w-0">{row.name}</span>{" "}
                <span className="shrink-0 font-mono text-xs text-muted-foreground">{row.abbreviation}</span>
              </FieldLabel>
            </Field>
          ))}
        </div>
      ) : null}
      {searchOpen ? (
          <Field>
            <FieldLabel htmlFor={`${idPrefix}-search`} className="sr-only">
              Buscar otra práctica
            </FieldLabel>
            <InputGroup>
              <InputGroupInput
                id={`${idPrefix}-search`}
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void run();
                  }
                }}
                placeholder="Buscar en el nomenclador"
                autoComplete="off"
                autoFocus={candidates.length > 0}
              />
              <InputGroupAddon align="inline-start">
                <SearchIcon />
              </InputGroupAddon>
              <InputGroupAddon align="inline-end">
                <InputGroupButton type="button" disabled={searching || !query.trim()} onClick={() => void run()}>
                  Buscar
                </InputGroupButton>
              </InputGroupAddon>
            </InputGroup>
            {failed ? <FieldDescription className="text-destructive">No se pudo buscar.</FieldDescription> : null}
            {found !== null && found.length === 0 ? <FieldDescription>Sin resultados.</FieldDescription> : null}
          </Field>
      ) : (
        <Button
          type="button"
          variant="ghost"
          size="xs"
          className="justify-self-start text-muted-foreground"
          aria-expanded={false}
          onClick={() => setSearchOpen(true)}
        >
          <PlusIcon data-icon="inline-start" />
          Buscar otra práctica
        </Button>
      )}
    </div>
  );
}
