import { useState, type FormEvent } from "react";
import { FlagIcon } from "lucide-react";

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
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

const NOTE_MAX = 2000;

type Props = {
  /** Resolves when the report is saved; rejects with the reason it was not. */
  onReport: (note: string) => Promise<void>;
};

/** Report something the agent got wrong (ADR 0086). Goes to the team, never to the patient. */
export function ReportDialog({ onReport }: Props) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reset = (next: boolean) => {
    setOpen(next);
    if (!next) {
      setNote("");
      setSent(false);
      setError(null);
    }
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      await onReport(note.trim());
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo enviar el reporte.");
    } finally {
      setSending(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={reset}>
      <Tooltip>
        <TooltipTrigger asChild>
          <DialogTrigger asChild>
            <Button type="button" variant="ghost" size="icon-sm" aria-label="Reportar un problema del agente en esta conversación">
              <FlagIcon />
            </Button>
          </DialogTrigger>
        </TooltipTrigger>
        <TooltipContent className="max-w-none whitespace-nowrap">Reportar un problema del agente en esta conversación</TooltipContent>
      </Tooltip>
      <DialogContent>
        {sent ? (
          <div className="grid gap-4">
            <DialogHeader>
              <DialogTitle>Reporte enviado</DialogTitle>
              <DialogDescription>Le llegó al equipo con la conversación. Gracias por avisar.</DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <DialogClose asChild>
                <Button type="button">Cerrar</Button>
              </DialogClose>
            </DialogFooter>
          </div>
        ) : (
          <form onSubmit={(event) => void submit(event)} className="grid gap-4">
            <DialogHeader>
              <DialogTitle>Reportar un problema del agente</DialogTitle>
              <DialogDescription>
                Le llega al equipo con la conversación completa. Al paciente no le llega nada.
              </DialogDescription>
            </DialogHeader>
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="report-note">¿Qué hizo mal? (opcional)</FieldLabel>
                <Textarea
                  id="report-note"
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                  maxLength={NOTE_MAX}
                  rows={4}
                  placeholder="Por ejemplo: leyó mal la obra social de la foto."
                />
                <FieldDescription>Sin datos del paciente: la conversación ya va adjunta.</FieldDescription>
              </Field>
            </FieldGroup>
            {error ? (
              <Alert variant="destructive">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            ) : null}
            <DialogFooter>
              <DialogClose asChild>
                <Button type="button" variant="outline">
                  Cancelar
                </Button>
              </DialogClose>
              <Button type="submit" disabled={sending}>
                Enviar reporte
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
