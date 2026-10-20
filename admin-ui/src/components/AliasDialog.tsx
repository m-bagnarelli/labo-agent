import { useState, type FormEvent } from "react";

import { aliasesApi } from "../lib/practices";
import { ApiError, type NomenRow } from "../lib/types";
import { NomenPicker } from "./NomenPicker";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldGroup, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { Input } from "@/components/ui/input";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Ticked when the dialog opens: the practice whose detail it was opened from. */
  initial?: NomenRow[];
  /** After a save; the caller reloads its lists. */
  onSaved: () => Promise<void> | void;
  onSessionLost: () => void;
};

/** «Agregar sinónimo»: how a study is written → one LabWin practice or several (ADR 0079). */
export function AliasDialog({ open, onOpenChange, initial = [], onSaved, onSessionLost }: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        {/* Mounted per opening: the form starts blank with `initial` ticked. */}
        {open ? (
          <AliasForm initial={initial} onDone={() => onOpenChange(false)} onSaved={onSaved} onSessionLost={onSessionLost} />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function AliasForm({
  initial,
  onDone,
  onSaved,
  onSessionLost,
}: {
  initial: NomenRow[];
  onDone: () => void;
  onSaved: () => Promise<void> | void;
  onSessionLost: () => void;
}) {
  const [written, setWritten] = useState("");
  const [picked, setPicked] = useState<NomenRow[]>(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!written.trim() || picked.length === 0) return;
    setSaving(true);
    setError(null);
    try {
      await aliasesApi.add(
        written.trim(),
        picked.map((row) => row.abbreviation),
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
        <DialogTitle>Agregar sinónimo</DialogTitle>
        <DialogDescription>
          Un estudio puede ser varias prácticas: «Urocultivo» es recuento de colonias, tipificación y antibiograma.
        </DialogDescription>
      </DialogHeader>
      <FieldGroup className="gap-4">
        <Field>
          <FieldLabel htmlFor="alias-written">Como lo escribe el médico</FieldLabel>
          <Input
            id="alias-written"
            value={written}
            onChange={(event) => setWritten(event.target.value)}
            placeholder="Por ejemplo «Urocultivo»"
            autoComplete="off"
            maxLength={255}
            required
          />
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
        <Button type="submit" disabled={saving || !written.trim() || picked.length === 0}>
          Guardar
        </Button>
      </DialogFooter>
    </form>
  );
}
