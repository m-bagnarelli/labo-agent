import { ClipboardListIcon } from "lucide-react";
import type { RequestOut, RequestSlot, SedeOut } from "../lib/types";
import { stateLabel, yesNo } from "../lib/states";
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
  unread_practice_count: "Sin leer",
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
  if (confirm === "no") return "Confirmación no";
  return null;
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
  if (field === "unread_practice_count") {
    const count = Number(value);
    return `${count} ${count === 1 ? "renglón" : "renglones"} de la orden`;
  }
  if (typeof value === "boolean") return yesNo(value);
  if (Array.isArray(value)) {
    // A line an operator removed («Quitar») is no longer on the request.
    const kept = value.filter(
      (item) => !(item && typeof item === "object" && (item as { removed?: unknown }).removed === true),
    );
    const names = kept.map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") {
        // The nomenclator name once resolved; as written while it is not.
        const { name, as_written } = item as { name?: unknown; as_written?: unknown };
        if (typeof name === "string" && name) return name;
        if (typeof as_written === "string" && as_written) return as_written;
      }
      return JSON.stringify(item);
    });
    return names.join(", ") || "—";
  }
  return String(value);
}

function showSlot(field: string, slot: RequestSlot, kind: string | null): boolean {
  if (slot.value == null) return false;
  if (field === "practices") return kind === "estudio_sin_orden";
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
      return Boolean(slot) && showSlot(entry[0], slot, request.kind);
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
