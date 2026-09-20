import type { RequestOut, RequestSlot, SedeOut } from "../lib/types";
import { stateLabel } from "../lib/states";

const SLOT_LABELS: Record<string, string> = {
  practices: "Prácticas",
  coverage: "Cobertura",
  particular: "Particular",
  sede_id: "Sede",
  sede: "Sede",
  dni: "DNI",
  has_order: "Tiene orden",
  insurer: "Cobertura",
};

const SOURCE_LABELS: Record<string, string> = {
  stated: "dicho",
  inferred: "inferido",
  from_order: "de la orden",
};

const OPEN_STATUSES = new Set(["COLLECTING", "EXTRACTING", "READY", "WRITING"]);

function confirmLabel(confirm: string): string | null {
  if (confirm === "pending") return null;
  if (confirm === "yes") return "sí";
  if (confirm === "no") return "no";
  return confirm;
}

function resolveSedeName(value: unknown, sedes: SedeOut[], fallbackName: string | null): string {
  if (value == null) return "—";
  const raw = String(value);
  const byId = sedes.find((sede) => sede.id === raw);
  if (byId) return byId.name;
  const bySlug = sedes.find((sede) => sede.slug === raw);
  if (bySlug) return bySlug.name;
  if (fallbackName) return fallbackName;
  return raw;
}

function slotValue(
  field: string,
  slot: RequestSlot,
  sedes: SedeOut[],
  sedeName: string | null,
): string {
  const value = slot.value;
  if (value == null) return "—";
  if (field === "sede_id") return resolveSedeName(value, sedes, sedeName);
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

function neededLabel(field: string): string {
  return SLOT_LABELS[field] ?? field;
}

type Props = {
  request: RequestOut | null;
  sedes: SedeOut[];
  sedeName: string | null;
};

export function DossierRequest({ request, sedes, sedeName }: Props) {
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
  const confirm = confirmLabel(request.confirm);

  return (
    <section className="border-b border-(--line) px-4 py-4">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-(--text-faint)">Pedido</p>
      <p className="mt-1 text-xs text-(--text-muted)">
        {stateLabel(request.status)}
        {OPEN_STATUSES.has(request.status) ? " · abierto" : ""}
        {request.kind ? ` · ${request.kind.replaceAll("_", " ")}` : ""}
        {confirm ? ` · confirmación ${confirm}` : ""}
      </p>
      {slots.length > 0 ? (
        <dl className="mt-3 space-y-2">
          {slots.map(([field, slot]) => (
            <div key={field} className="grid grid-cols-[92px_1fr] gap-2 text-sm">
              <dt className="text-(--text-faint)">{SLOT_LABELS[field] ?? field}</dt>
              <dd>
                {slotValue(field, slot, sedes, sedeName)}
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
          Falta: {request.needed.map(neededLabel).join(", ")}
        </p>
      ) : null}
    </section>
  );
}
