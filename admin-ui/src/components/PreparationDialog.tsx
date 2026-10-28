import { useState, type FormEvent } from "react";

import { preparationsApi, type PreparationRow } from "../lib/preparations";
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
import { Field, FieldDescription, FieldGroup, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

// The server's limit: room for the closing around it in one WhatsApp message.
const BODY_MAX = 3500;

type Props = {
  /** The preparation edited, «new» for a new one, null closes the dialog. */
  row: PreparationRow | "new" | null;
  onClose: () => void;
  /** After a save, with the row as the server stored it. */
  onSaved: (row: PreparationRow) => void;
  /** It was deleted meanwhile: the caller reloads. */
  onGone: () => void;
  onSessionLost: () => void;
};

/** An admin writes a preparation as the laboratory gives it and picks the practices it applies to (ADR 0108). */
export function PreparationDialog({ row, onClose, onSaved, onGone, onSessionLost }: Props) {
  return (
    <Dialog
      open={row !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="sm:max-w-2xl">
        {/* Mounted per opening: the form starts from the row as listed. */}
        {row ? (
          <PreparationForm
            row={row === "new" ? null : row}
            onSaved={onSaved}
            onGone={onGone}
            onSessionLost={onSessionLost}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

type FormProps = Omit<Props, "row" | "onClose"> & { row: PreparationRow | null };

function PreparationForm({ row, onSaved, onGone, onSessionLost }: FormProps) {
  const [title, setTitle] = useState(row?.title ?? "");
  const [body, setBody] = useState(row?.body ?? "");
  const [picked, setPicked] = useState<NomenRow[]>(() =>
    (row?.practices ?? []).map((p) => ({ abbreviation: p.abrev, name: p.nombre || p.abrev })),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = title.trim() !== "" && body.trim() !== "" && body.length <= BODY_MAX;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ready) return;
    setSaving(true);
    setError(null);
    const input = { title: title.trim(), body, abrevs: picked.map((p) => p.abbreviation) };
    try {
      onSaved(row ? await preparationsApi.update(row.id, input) : await preparationsApi.create(input));
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) onSessionLost();
      else if (err instanceof ApiError && err.status === 404) onGone();
      else if (err instanceof ApiError && err.code === "practice_taken") {
        const abrev = typeof err.data?.abrev === "string" ? err.data.abrev : "Una de las prácticas";
        const other = typeof err.data?.title === "string" ? err.data.title : "otra preparación";
        setError(`${abrev} ya está en «${other}». Cada práctica tiene una sola preparación: sacala de ahí primero.`);
      } else if (err instanceof ApiError && err.code === "title_taken") {
        setError("Ya hay una preparación con ese nombre.");
      } else if (err instanceof ApiError && err.code === "unknown_practice") {
        setError("Alguna de las prácticas no está en el nomenclador que usa el bot.");
      } else setError("No se pudo guardar. Intentá de nuevo.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form method="post" onSubmit={(event) => void submit(event)} className="grid gap-5">
      <DialogHeader>
        <DialogTitle className="text-pretty">{row ? row.title : "Nueva preparación"}</DialogTitle>
        <DialogDescription>
          Cuando el pedido incluye alguna de estas prácticas, el bot manda este texto tal cual al final del cierre.
        </DialogDescription>
      </DialogHeader>
      <FieldGroup className="gap-4">
        <Field>
          <FieldLabel htmlFor="preparation-title">Nombre</FieldLabel>
          <Input
            id="preparation-title"
            name="title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={120}
            autoComplete="off"
            aria-describedby="preparation-title-help"
            required
          />
          <FieldDescription id="preparation-title-help">El paciente lo ve en negrita arriba del texto.</FieldDescription>
        </Field>
        <Field data-invalid={body.length > BODY_MAX || undefined}>
          <FieldLabel htmlFor="preparation-body">Indicaciones</FieldLabel>
          <Textarea
            id="preparation-body"
            name="body"
            value={body}
            onChange={(event) => setBody(event.target.value)}
            rows={10}
            aria-invalid={body.length > BODY_MAX || undefined}
            aria-describedby="preparation-body-help"
            className="max-h-[50vh]"
            required
          />
          <FieldDescription id="preparation-body-help">
            Como lo escribe el laboratorio: el bot no lo cambia. {body.length}/{BODY_MAX} caracteres.
          </FieldDescription>
        </Field>
        <FieldSet>
          <FieldLegend variant="label">Prácticas</FieldLegend>
          <FieldDescription>
            Sin prácticas queda en «Falta confirmar» y el bot no la manda. Una práctica va en una sola preparación.
          </FieldDescription>
          <NomenPicker
            idPrefix="preparation-practice"
            search={(q) => preparationsApi.searchPractices(q)}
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
        <Button type="submit" disabled={saving || !ready}>
          Guardar
        </Button>
      </DialogFooter>
    </form>
  );
}
