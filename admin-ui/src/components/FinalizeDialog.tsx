import { useState, type FormEvent } from "react";

import { OUTCOME_LABELS } from "../lib/states";
import type { CaseOutcome } from "../lib/types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

const OUTCOMES = Object.keys(OUTCOME_LABELS) as CaseOutcome[];

type Props = {
  busy: boolean;
  onFinalize: (outcome: CaseOutcome, protocol?: string) => Promise<boolean>;
};

/** Close a handed-off case with an outcome (ADR 0065). Sends nothing to the patient. */
export function FinalizeDialog({ busy, onFinalize }: Props) {
  const [open, setOpen] = useState(false);
  const [outcome, setOutcome] = useState<CaseOutcome | "">("");
  const [protocol, setProtocol] = useState("");

  const needsProtocol = outcome === "loaded_by_hand";
  const ready = outcome !== "" && (!needsProtocol || protocol.trim() !== "");

  const reset = (next: boolean) => {
    setOpen(next);
    if (!next) {
      setOutcome("");
      setProtocol("");
    }
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (outcome === "" || !ready) return;
    const ok = await onFinalize(outcome, needsProtocol ? protocol.trim() : undefined);
    if (ok) reset(false);
  };

  return (
    <Dialog open={open} onOpenChange={reset}>
      <DialogTrigger asChild>
        <Button type="button" variant="outline" size="sm" disabled={busy}>
          Finalizar
        </Button>
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={(event) => void submit(event)} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>Finalizar el caso</DialogTitle>
            <DialogDescription>
              Sale de la cola de derivadas. Al paciente no le llega nada: si hace falta, escribile vos.
            </DialogDescription>
          </DialogHeader>
          <FieldGroup>
            <Field>
              <FieldLabel htmlFor="finalize-outcome">Cómo terminó</FieldLabel>
              <Select value={outcome} onValueChange={(value) => setOutcome(value as CaseOutcome)} required>
                <SelectTrigger id="finalize-outcome" className="w-full">
                  <SelectValue placeholder="Elegí un resultado" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    {OUTCOMES.map((value) => (
                      <SelectItem key={value} value={value}>
                        {OUTCOME_LABELS[value]}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                </SelectContent>
              </Select>
            </Field>
            {needsProtocol ? (
              <Field>
                <FieldLabel htmlFor="finalize-protocol">Número de protocolo</FieldLabel>
                <Input
                  id="finalize-protocol"
                  value={protocol}
                  onChange={(event) => setProtocol(event.target.value)}
                  required
                  maxLength={32}
                  autoComplete="off"
                  inputMode="numeric"
                />
                <FieldDescription>El que te dio LabWin al cargar la orden.</FieldDescription>
              </Field>
            ) : null}
          </FieldGroup>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancelar
              </Button>
            </DialogClose>
            <Button type="submit" disabled={!ready || busy}>
              Finalizar
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
