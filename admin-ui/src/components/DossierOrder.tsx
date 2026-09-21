import type { OrderOut } from "../lib/types";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty";

export function DossierOrder({ order }: { order: OrderOut | null }) {
  if (!order) {
    return (
      <section className="px-4 py-4">
        <Empty className="border-0 p-0">
          <EmptyHeader>
            <EmptyTitle>Sin orden</EmptyTitle>
            <EmptyDescription>Todavía no hay orden en este hilo.</EmptyDescription>
          </EmptyHeader>
        </Empty>
      </section>
    );
  }
  return (
    <section className="px-4 py-4">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Orden</p>
      <p className="mt-1 text-xs text-muted-foreground">
        estado {order.status}
        {order.labwin_numero ? ` · protocolo ${order.labwin_numero}` : ""}
        {order.labwin_sucursal ? ` · ${order.labwin_sucursal}` : ""}
      </p>
    </section>
  );
}
