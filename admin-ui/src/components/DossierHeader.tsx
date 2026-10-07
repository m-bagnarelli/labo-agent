import type { ReactNode } from "react";

import type { ConversationDetailOut, ResolutionOut } from "../lib/types";
import { outcomeLabel, stateLabel } from "../lib/states";
import { formatClock, formatDay, formatPhone, formatWait } from "../lib/time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";

type Props = {
  detail: ConversationDetailOut;
  actions?: ReactNode;
};

export function DossierHeader({ detail, actions }: Props) {
  const name = detail.dossier?.patient.name;
  return (
    <header className="px-4 py-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs text-muted-foreground">Expediente</p>
          <h2 className="font-heading text-base font-semibold text-pretty">{name ?? formatPhone(detail.wa_phone)}</h2>
          {name ? <p className="mt-1 font-mono text-xs text-muted-foreground">{formatPhone(detail.wa_phone)}</p> : null}
        </div>
        {actions}
      </div>
      <p className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <Badge variant="outline">{stateLabel(detail.state)}</Badge>
        <span>En este estado hace {formatWait(detail.state_changed_at)}</span>
      </p>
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
