import { FileTextIcon } from "lucide-react";
import type { OrderOut } from "../lib/types";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";

export function DossierOrder({ order }: { order: OrderOut | null }) {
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
  return (
    <section className="px-4 py-4">
      <h3 className="font-heading text-sm font-semibold">Orden</h3>
      <p className="mt-1 text-xs text-muted-foreground">
        estado {order.status}
        {order.labwin_numero ? ` · protocolo ${order.labwin_numero}` : ""}
        {order.labwin_sucursal ? ` · ${order.labwin_sucursal}` : ""}
      </p>
    </section>
  );
}
