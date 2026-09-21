import { ClipboardListIcon } from "lucide-react";
import type { RequestOut, RequestSlot, SedeOut } from "../lib/types";
import { stateLabel } from "../lib/states";
import { formatDocumentNumber } from "../lib/time";
import { Badge } from "@/components/ui/badge";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";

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

const KIND_LABELS: Record<string, string> = {
  order_photo: "Foto de orden",
  estudio_sin_orden: "Sin orden",
};

const REQUEST_STATUS_LABELS: Record<string, string> = {
  HUMAN: "En persona",
  NONE: "Ninguno",
};

function requestStatusLabel(status: string): string {
  return REQUEST_STATUS_LABELS[status] ?? stateLabel(status);
}

function kindLabel(kind: string | null): string | null {
  if (!kind) return null;
  return KIND_LABELS[kind] ?? kind.replaceAll("_", " ");
}

function confirmLabel(confirm: string): string | null {
  if (confirm === "pending") return null;
  if (confirm === "yes") return "Confirmación sí";
  if (confirm === "no") return "Confirmación no";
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
  if (field === "dni") return formatDocumentNumber(String(value));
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

function showSlot(field: string, slot: RequestSlot): boolean {
  if (slot.value == null) return false;
  if (field === "practices") return false;
  if (field === "particular" && slot.value === false) return false;
  return true;
}

const NEEDED_ROW: Record<string, { field: string; label: string }> = {
  sede: { field: "sede", label: "Sede" },
  insurer: { field: "coverage", label: "Cobertura" },
  dni: { field: "dni", label: "DNI" },
};

function hasField(rows: { field: string }[], field: string): boolean {
  if (rows.some((row) => row.field === field)) return true;
  if (field === "sede") return rows.some((row) => row.field === "sede_id");
  if (field === "coverage") return rows.some((row) => row.field === "insurer");
  return false;
}

type Props = {
  request: RequestOut | null;
  sedes: SedeOut[];
  sedeName: string | null;
};

export function DossierRequest({ request, sedes, sedeName }: Props) {
  if (!request) {
    return (
      <section className="px-4 py-4">
        <Empty className="border-0 p-0">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <ClipboardListIcon />
            </EmptyMedia>
            <EmptyTitle>Sin pedido</EmptyTitle>
            <EmptyDescription>Todavía no hay pedido en este hilo.</EmptyDescription>
          </EmptyHeader>
        </Empty>
      </section>
    );
  }

  const rows: { field: string; label: string; value: string }[] = Object.entries(request.slots)
    .filter((entry): entry is [string, RequestSlot] => {
      const slot = entry[1];
      return Boolean(slot) && showSlot(entry[0], slot);
    })
    .map(([field, slot]) => ({
      field,
      label: SLOT_LABELS[field] ?? field,
      value: slotValue(field, slot, sedes, sedeName),
    }));
  for (const need of request.needed) {
    const empty = NEEDED_ROW[need];
    if (!empty || hasField(rows, empty.field)) continue;
    rows.push({ field: empty.field, label: empty.label, value: "—" });
  }
  const kind = kindLabel(request.kind);
  const confirm = confirmLabel(request.confirm);

  return (
    <section className="px-4 py-4">
      <h3 className="font-heading text-sm font-semibold text-pretty">Pedido</h3>
      <div className="mt-2 flex flex-wrap gap-1.5">
        <Badge variant="outline">{requestStatusLabel(request.status)}</Badge>
        {kind ? <Badge variant="secondary">{kind}</Badge> : null}
        {confirm ? <Badge variant="outline">{confirm}</Badge> : null}
      </div>
      {rows.length > 0 ? (
        <dl className="mt-3 flex flex-col gap-2">
          {rows.map((row) => (
            <div key={row.field} className="grid grid-cols-[92px_1fr] gap-2 text-sm">
              <dt className="text-muted-foreground">{row.label}</dt>
              <dd className={row.value === "—" ? "text-muted-foreground" : undefined}>{row.value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="mt-3 text-sm text-pretty text-muted-foreground">Sin casillas todavía.</p>
      )}
    </section>
  );
}
