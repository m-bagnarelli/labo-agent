import type { RequestOut, RequestSlot } from "../lib/types";

const SLOT_LABELS: Record<string, string> = {
  practices: "Prácticas",
  coverage: "Cobertura",
  particular: "Particular",
  sede_id: "Sede",
  dni: "DNI",
  has_order: "Tiene orden",
};

const SOURCE_LABELS: Record<string, string> = {
  stated: "dicho",
  inferred: "inferido",
  from_order: "de la orden",
};

const OPEN_STATUSES = new Set(["COLLECTING", "EXTRACTING", "READY", "WRITING"]);

function slotValue(slot: RequestSlot): string {
  const value = slot.value;
  if (value == null) return "—";
  if (typeof value === "boolean") return value ? "sí" : "no";
  if (Array.isArray(value)) {
    const names = value.map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object" && "name" in item) {
        const name = (item as { name?: unknown }).name;
        return typeof name === "string" ? name : JSON.stringify(item);
      }
      if (item && typeof item === "object" && "as_written" in item) {
        const name = (item as { as_written?: unknown }).as_written;
        return typeof name === "string" ? name : JSON.stringify(item);
      }
      return JSON.stringify(item);
    });
    return names.join(", ") || "—";
  }
  return String(value);
}

type Props = {
  request: RequestOut | null;
};

export function DossierRequest({ request }: Props) {
  if (!request) {
    return (
      <section className="border-b border-(--line) px-4 py-4 text-sm text-(--text-muted)">
        Todavía no hay pedido en este hilo.
      </section>
    );
  }

  const slots = Object.entries(request.slots).filter(
    (entry): entry is [string, RequestSlot] => {
      const slot = entry[1];
      return Boolean(slot) && slot.value != null;
    },
  );

  return (
    <section className="border-b border-(--line) px-4 py-4">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">Pedido</p>
      <p className="mt-1 text-xs text-(--text-muted)">
        {request.status}
        {OPEN_STATUSES.has(request.status) ? " · abierto" : ""}
        {request.kind ? ` · ${request.kind.replaceAll("_", " ")}` : ""}
        {request.confirm !== "pending" ? ` · confirm ${request.confirm}` : ""}
      </p>
      {slots.length > 0 ? (
        <dl className="mt-3 space-y-2">
          {slots.map(([field, slot]) => (
            <div key={field} className="grid grid-cols-[92px_1fr] gap-2 text-sm">
              <dt className="text-(--text-faint)">{SLOT_LABELS[field] ?? field}</dt>
              <dd>
                {slotValue(slot)}
                <span className="ml-2 font-mono text-[10px] uppercase tracking-wide text-(--text-faint)">
                  {SOURCE_LABELS[slot.source] ?? slot.source}
                </span>
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="mt-2 text-sm text-(--text-muted)">Sin casillas todavía.</p>
      )}
      {request.needed.length > 0 ? (
        <p className="mt-3 text-xs text-(--text-muted)">
          Falta: {request.needed.join(", ")}
        </p>
      ) : null}
    </section>
  );
}
