import { FileTextIcon } from "lucide-react";
import type { LabwinWriteStatus, OrderOut } from "../lib/types";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";

const ORDER_STATUS_LABELS: Record<string, string> = {
  extracted: "Leída",
  validated: "Validada",
  confirmed: "Confirmada",
  loaded: "Cargada",
  failed: "Falló",
};

const WRITE_STATUS_LABELS: Record<string, string> = {
  success: "Alta ok",
  failed: "Alta falló",
  dry_run: "Simulado",
};

function orderStatusLabel(status: string): string {
  return ORDER_STATUS_LABELS[status] ?? status;
}

function writeStatusLabel(status: LabwinWriteStatus): string {
  return WRITE_STATUS_LABELS[status] ?? status;
}

type Props = {
  order: OrderOut | null;
  writeStatus: LabwinWriteStatus | null;
};

export function DossierOrder({ order, writeStatus }: Props) {
  if (!order) {
    return (
      <section className="px-4 py-4">
        <Empty className="border-0 p-0">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <FileTextIcon />
            </EmptyMedia>
            <EmptyTitle>Sin orden</EmptyTitle>
            <EmptyDescription>Todavía no hay orden en este hilo.</EmptyDescription>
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
  if (order.labwin_sucursal) {
    rows.push({ label: "Sucursal", value: order.labwin_sucursal });
  }
  if (writeStatus) {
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
