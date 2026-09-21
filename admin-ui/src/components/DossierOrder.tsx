import { FileTextIcon } from "lucide-react";
import type { LabwinWriteStatus, OrderOut, RequestOut } from "../lib/types";
import { writeStatusLabel } from "../lib/states";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";

const ORDER_STATUS_LABELS: Record<string, string> = {
  extracted: "Leída",
  validated: "Validada",
  confirmed: "Confirmada",
  loaded: "Cargada",
  failed: "Falló",
};

function orderStatusLabel(status: string): string {
  return ORDER_STATUS_LABELS[status] ?? status;
}

type Props = {
  order: OrderOut | null;
  writeStatus: LabwinWriteStatus | null;
  request: RequestOut | null;
};

export function DossierOrder({ order, writeStatus, request }: Props) {
  if (!order) {
    const walkIn = request?.kind === "estudio_sin_orden";
    return (
      <section className="px-4 py-4">
        <Empty className="border-0 p-0">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <FileTextIcon />
            </EmptyMedia>
            <EmptyTitle>{walkIn ? "Sin alta" : "Sin orden"}</EmptyTitle>
            <EmptyDescription>
              {walkIn
                ? "No hay alta en LabWin. Se acerca a la sede."
                : "Todavía no hay orden en este hilo."}
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      </section>
    );
  }

  const rows: { label: string; value: string }[] = [
    { label: "Estado", value: orderStatusLabel(order.status) },
  ];
  if (order.labwin_numero) {
    rows.push({ label: "Protocolo", value: order.labwin_numero });
  }
  if (writeStatus && writeStatus !== "success") {
    rows.push({ label: "Alta", value: writeStatusLabel(writeStatus) });
  }
  const awaitingAlta = !order.labwin_numero && !writeStatus;

  return (
    <section className="px-4 py-4">
      <h3 className="font-heading text-sm font-semibold text-pretty">Orden</h3>
      <dl className="mt-3 flex flex-col gap-2">
        {rows.map((row) => (
          <div key={row.label} className="grid grid-cols-[92px_1fr] gap-2 text-sm">
            <dt className="text-muted-foreground">{row.label}</dt>
            <dd>{row.value}</dd>
          </div>
        ))}
      </dl>
      {awaitingAlta ? (
        <p className="mt-3 text-sm text-pretty text-muted-foreground">Todavía no hay alta.</p>
      ) : null}
    </section>
  );
}
