import { useState, type FormEvent } from "react";

import { pesos, pricesApi, type PriceRow } from "../lib/prices";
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

type Props = {
  /** The study edited; null closes the dialog. */
  row: PriceRow | null;
  onClose: () => void;
  /** After a save, with the row as the server stored it. */
  onSaved: (row: PriceRow) => void;
  /** The study is gone (a new list was loaded meanwhile): the caller reloads. */
  onGone: () => void;
  onSessionLost: () => void;
};

/** «17000», «17.000», «$ 17.000» → 17000; anything else, null. */
function parseAmount(text: string): number | null {
  const digits = text.replace(/[$\s.]/g, "");
  return /^\d+$/.test(digits) && Number(digits) > 0 ? Number(digits) : null;
}

/** An admin edits one study of the list: its price and the practices it is (ADR 0097). */
export function PriceDialog({ row, onClose, onSaved, onGone, onSessionLost }: Props) {
  return (
    <Dialog
      open={row !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="sm:max-w-lg">
        {/* Mounted per opening: the form starts from the row as listed. */}
        {row ? (
          <PriceForm row={row} onSaved={onSaved} onGone={onGone} onSessionLost={onSessionLost} />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function PriceForm({ row, onSaved, onGone, onSessionLost }: Omit<Props, "row" | "onClose"> & { row: PriceRow }) {
  const [amountText, setAmountText] = useState(String(row.amount));
  const [picked, setPicked] = useState<NomenRow[]>(() =>
    row.practices.map((p) => ({ abbreviation: p.abrev, name: p.nombre || p.abrev })),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const amount = parseAmount(amountText);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (amount === null) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await pricesApi.update(
        row.key,
        amount,
        picked.map((p) => p.abbreviation),
      );
      onSaved(saved);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) onSessionLost();
      else if (err instanceof ApiError && err.status === 404) onGone();
      else if (err instanceof ApiError && err.code === "practices_taken") {
        const other = typeof err.data?.name === "string" ? err.data.name : null;
        setError(
          other
            ? `Esas prácticas ya tienen precio en «${other}». Un mismo conjunto de prácticas tiene un solo precio.`
            : "Esas prácticas ya tienen precio en otro estudio.",
        );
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
        <DialogTitle className="text-pretty">{row.written.trim()}</DialogTitle>
        <DialogDescription>
          El bot cita este precio con el nombre de la lista cuando un paciente pide exactamente estas prácticas.
        </DialogDescription>
      </DialogHeader>
      <FieldGroup className="gap-4">
        <Field data-invalid={amount === null || undefined}>
          <FieldLabel htmlFor="price-amount">Precio particular</FieldLabel>
          <Input
            id="price-amount"
            name="amount"
            inputMode="numeric"
            value={amountText}
            onChange={(event) => setAmountText(event.target.value)}
            autoComplete="off"
            aria-invalid={amount === null || undefined}
            aria-describedby="price-amount-help"
            className="max-w-40 font-mono"
            required
          />
          <FieldDescription id="price-amount-help">
            {amount === null ? "Pesos enteros, sin centavos." : `El bot dice ${pesos(amount)}.`}
          </FieldDescription>
        </Field>
        <FieldSet>
          <FieldLegend variant="label">Prácticas de LabWin</FieldLegend>
          <FieldDescription>
            Un estudio puede ser varias prácticas: «Urocultivo» es recuento de colonias, tipificación y antibiograma. Sin
            prácticas queda en «Falta confirmar» y el bot no cita el precio.
          </FieldDescription>
          <NomenPicker
            idPrefix="price-practice"
            search={(q) => pricesApi.searchPractices(q)}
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
        <Button type="submit" disabled={saving || amount === null}>
          Guardar
        </Button>
      </DialogFooter>
    </form>
  );
}
