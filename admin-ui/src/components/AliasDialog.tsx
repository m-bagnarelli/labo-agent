import { useState, type FormEvent } from "react";

import { aliasesApi, type PracticeAlias, type PracticeRef } from "../lib/practices";
import { ApiError, type NomenRow } from "../lib/types";
import { NomenPicker } from "./NomenPicker";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Ticked when the dialog opens: the practice whose detail it was opened from. */
  initial?: NomenRow[];
  /** A synonym to edit: its text stays, its practices and condition can change. */
  editing?: PracticeAlias | null;
  /** After a save; the caller reloads its lists. */
  onSaved: () => Promise<void> | void;
  onSessionLost: () => void;
};

const toRows = (refs: PracticeRef[] | null | undefined): NomenRow[] =>
  (refs ?? []).map((ref) => ({
    abbreviation: ref.abrev,
    name: ref.nombre || ref.abrev,
  }));

/**
 * «Agregar sinónimo» / «Editar sinónimo»: how a study is written → one LabWin practice or several (ADR 0079),
 * optionally only when the same order also asks for another practice («TG» → TGL next to a lipid profile, ADR 0091).
 */
export function AliasDialog({ open, onOpenChange, initial = [], editing = null, onSaved, onSessionLost }: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        {/* Mounted per opening: the form starts blank with `initial` ticked, or with the synonym being edited. */}
        {open ? (
          <AliasForm
            initial={initial}
            editing={editing}
            onDone={() => onOpenChange(false)}
            onSaved={onSaved}
            onSessionLost={onSessionLost}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function AliasForm({
  initial,
  editing,
  onDone,
  onSaved,
  onSessionLost,
}: {
  initial: NomenRow[];
  editing: PracticeAlias | null;
  onDone: () => void;
  onSaved: () => Promise<void> | void;
  onSessionLost: () => void;
}) {
  const [written, setWritten] = useState(editing?.written ?? "");
  const [picked, setPicked] = useState<NomenRow[]>(() => (editing ? toRows(editing.practices) : initial));
  const [conditional, setConditional] = useState(Boolean(editing?.requires_any?.length));
  const [required, setRequired] = useState<NomenRow[]>(() => toRows(editing?.requires_any));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const missingCondition = conditional && required.length === 0;
  const ready = Boolean(written.trim()) && picked.length > 0 && !missingCondition;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ready) return;
    setSaving(true);
    setError(null);
    try {
      await aliasesApi.add(
        written.trim(),
        picked.map((row) => row.abbreviation),
        conditional ? required.map((row) => row.abbreviation) : [],
      );
      onDone();
      await onSaved();
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) onSessionLost();
      else setError("No se pudo guardar. Revisá las prácticas e intentá de nuevo.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={(event) => void submit(event)} className="grid gap-5">
      <DialogHeader>
        <DialogTitle>{editing ? "Editar sinónimo" : "Agregar sinónimo"}</DialogTitle>
        <DialogDescription>
          Un estudio puede ser varias prácticas: «Urocultivo» es recuento de colonias, tipificación y antibiograma. Se
          guarda para todos los laboratorios.
        </DialogDescription>
      </DialogHeader>
      <FieldGroup className="gap-4">
        <Field>
          <FieldLabel htmlFor="alias-written">Como lo escribe el médico</FieldLabel>
          <Input
            id="alias-written"
            name="written"
            value={written}
            onChange={(event) => setWritten(event.target.value)}
            placeholder="Por ejemplo «Urocultivo»"
            autoComplete="off"
            spellCheck={false}
            maxLength={255}
            readOnly={editing !== null}
            aria-describedby={editing ? "alias-written-help" : undefined}
            required
          />
          {editing ? (
            <FieldDescription id="alias-written-help">
              Para otra forma de escribirlo, agregá un sinónimo nuevo.
            </FieldDescription>
          ) : null}
        </Field>
        <FieldSet>
          <FieldLegend variant="label">Prácticas de LabWin</FieldLegend>
          <NomenPicker
            idPrefix="alias-practice"
            search={(q) => aliasesApi.searchNomen(q)}
            selected={picked}
            onChange={setPicked}
          />
        </FieldSet>
        <Field orientation="horizontal">
          <Checkbox
            id="alias-conditional"
            name="conditional"
            checked={conditional}
            onCheckedChange={(value) => setConditional(value === true)}
            aria-describedby="alias-conditional-help"
          />
          <FieldContent>
            <FieldLabel htmlFor="alias-conditional" className="font-normal">
              Solo si la orden también pide otra práctica
            </FieldLabel>
            <FieldDescription id="alias-conditional-help">
              Por ejemplo, «TG» es triglicéridos cuando la orden pide colesterol, HDL o LDL. Si no, una persona elige.
            </FieldDescription>
          </FieldContent>
        </Field>
        {conditional ? (
          <FieldSet>
            <FieldLegend variant="label">La orden también tiene que pedir alguna de estas</FieldLegend>
            <NomenPicker
              idPrefix="alias-requires"
              search={(q) => aliasesApi.searchNomen(q)}
              selected={required}
              onChange={setRequired}
            />
          </FieldSet>
        ) : null}
      </FieldGroup>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline" disabled={saving}>
            Cancelar
          </Button>
        </DialogClose>
        <Button type="submit" disabled={saving || !ready}>
          Guardar
        </Button>
      </DialogFooter>
    </form>
  );
}
