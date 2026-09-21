import type { ConversationDetailOut } from "../lib/types";
import { stateLabel } from "../lib/states";
import { formatPhone, formatWait } from "../lib/time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";

type Props = {
  detail: ConversationDetailOut;
};

export function DossierHeader({ detail }: Props) {
  return (
    <header className="px-4 py-4">
      <h2 className="font-heading text-lg font-semibold">Expediente</h2>
      <p className="mt-1 font-mono text-xs text-muted-foreground">{formatPhone(detail.wa_phone)}</p>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Badge variant="outline">{stateLabel(detail.state)}</Badge>
        <Badge variant={detail.labwin_backend === "mock" ? "default" : "secondary"}>
          {detail.labwin_backend === "mock" ? "LabWin de prueba" : "LabWin laboratorio"}
        </Badge>
        {detail.labwin_write_status ? (
          <Badge variant={writeVariant(detail.labwin_write_status)}>
            {statusLabel(detail.labwin_write_status)}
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

function writeVariant(status: string): "destructive" | "ok" | "outline" {
  if (status === "failed") return "destructive";
  if (status === "success") return "ok";
  return "outline";
}

function statusLabel(status: string): string {
  if (status === "success") return "Alta ok";
  if (status === "failed") return "Alta falló";
  if (status === "dry_run") return "Simulado";
  return status;
}
