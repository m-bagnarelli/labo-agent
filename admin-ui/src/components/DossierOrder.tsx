import type { OrderOut } from "../lib/types";

export function DossierOrder({ order }: { order: OrderOut | null }) {
  if (!order) {
    return (
      <section className="px-4 py-4 text-sm text-(--text-muted)">Todavía no hay orden en este hilo.</section>
    );
  }
  return (
    <section className="border-b border-(--line) px-4 py-4">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">Orden</p>
      <p className="mt-1 text-xs text-(--text-muted)">
        estado {order.status}
        {order.labwin_numero ? ` · protocolo ${order.labwin_numero}` : ""}
        {order.labwin_sucursal ? ` · ${order.labwin_sucursal}` : ""}
      </p>
    </section>
  );
}
