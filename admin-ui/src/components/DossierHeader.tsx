import type { ReactNode } from "react";

import type { ResolutionOut } from "../lib/types";
import { outcomeLabel } from "../lib/states";
import { formatClock, formatDay } from "../lib/time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

type Props = {
  actions?: ReactNode;
};

/** The dossier's bar: the patient and the case state are in the thread's header. */
export function DossierHeader({ actions }: Props) {
  return (
    <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b px-4">
      <h2 className="text-[11px] font-medium tracking-wider text-muted-foreground uppercase">Expediente</h2>
      {actions}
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
  const who = resolution.operator ?? "token de administración";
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
