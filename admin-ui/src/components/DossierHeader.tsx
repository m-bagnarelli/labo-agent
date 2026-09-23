import type { ReactNode } from "react";

import type { ConversationDetailOut, ResolutionOut } from "../lib/types";
import { outcomeLabel, stateLabel, writeStatusLabel } from "../lib/states";
import { formatClock, formatDay, formatPhone, formatWait } from "../lib/time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";

type Props = {
  detail: ConversationDetailOut;
  actions?: ReactNode;
};

export function DossierHeader({ detail, actions }: Props) {
  return (
    <header className="px-4 py-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-heading text-base font-semibold">Expediente</h2>
          <p className="mt-1 font-mono text-xs text-muted-foreground">{formatPhone(detail.wa_phone)}</p>
        </div>
        {actions}
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Badge variant="outline">{stateLabel(detail.state)}</Badge>
        {detail.labwin_write_status ? (
          <Badge variant={writeVariant(detail.labwin_write_status)}>
            {writeStatusLabel(detail.labwin_write_status)}
          </Badge>
        ) : null}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        En este estado hace {formatWait(detail.state_changed_at)}
        {detail.sede_name ? ` · ${detail.sede_name}` : ""}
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

function writeVariant(status: string): "destructive" | "ok" | "outline" {
  if (status === "failed") return "destructive";
  if (status === "success") return "ok";
  return "outline";
}
