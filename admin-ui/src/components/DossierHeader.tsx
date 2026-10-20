import type { ResolutionOut } from "../lib/types";
import { outcomeLabel } from "../lib/states";
import { formatClock, formatDay } from "../lib/time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

/** The dossier's bar, titled like the queue's «Conversaciones»: a pane, above its uppercase sections.
 * The patient and the case state are in the thread's header. */
export function DossierHeader() {
  return (
    <header className="flex h-12 shrink-0 items-center border-b px-4">
      <h2 className="font-heading text-base font-semibold">Expediente</h2>
    </header>
  );
}

export function LabwinError({ message }: { message: string }) {
  return (
    <Alert variant="destructive" className="rounded-none border-x-0 border-t-0">
      <AlertTitle>Error LabWin</AlertTitle>
      <AlertDescription>{message}</AlertDescription>
    </Alert>
  );
}

/** The latest operator close (ADR 0065). The LabWin error above it, if any, is history. */
export function CaseResolution({ resolution }: { resolution: ResolutionOut }) {
  // An abandoned request was closed by the system after a day (ADR 0090), not by anyone.
  const who =
    resolution.outcome === "abandoned" ? "Cierre automático" : (resolution.operator ?? "token de administración");
  return (
    <Alert className="rounded-none border-x-0 border-t-0">
      <AlertTitle>Caso finalizado: {outcomeLabel(resolution.outcome)}</AlertTitle>
      <AlertDescription>
        {resolution.protocol ? `Protocolo ${resolution.protocol} · ` : ""}
        {who} · {formatDay(resolution.created_at)} {formatClock(resolution.created_at)}
      </AlertDescription>
    </Alert>
  );
}
