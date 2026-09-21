import { InboxIcon } from "lucide-react";

import type { ConversationOut, SedeOut } from "../lib/types";
import { cn } from "@/lib/utils";
import { groupQueue, matchesQuery, type QueueGroupId } from "../lib/queue";
import { STATE_FILTER_OPTIONS, stateLabel } from "../lib/states";
import { formatPhone, formatWait } from "../lib/time";
import { Badge } from "@/components/ui/badge";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";

type Props = {
  rows: ConversationOut[];
  selectedId: string | null;
  query: string;
  stateFilter: string;
  sedeFilter: string;
  sedes: SedeOut[];
  onQuery: (value: string) => void;
  onStateFilter: (value: string) => void;
  onSedeFilter: (value: string) => void;
  onSelect: (id: string) => void;
};

const ALL = "__all__";

const GROUP_TONE: Record<QueueGroupId, string> = {
  human: "text-human",
  labwin: "text-destructive",
  taken: "text-primary",
  open: "text-muted-foreground",
  done: "text-ok",
};

export function QueuePane({
  rows,
  selectedId,
  query,
  stateFilter,
  sedeFilter,
  sedes,
  onQuery,
  onStateFilter,
  onSedeFilter,
  onSelect,
}: Props) {
  const selectedSede = sedes.find((sede) => sede.id === sedeFilter);
  const visible = rows.filter((row) => {
    if (!matchesQuery(row, query)) return false;
    if (!selectedSede) return true;
    return row.sede_name === selectedSede.name;
  });
  const groups = groupQueue(visible);

  return (
    <aside className="flex h-full min-h-0 flex-col border-r bg-background">
      <header className="px-4 py-4">
        <div className="flex items-baseline justify-between">
          <h2 className="font-heading text-lg font-semibold">Conversaciones</h2>
          <p className="font-mono text-xs text-muted-foreground">{visible.length}</p>
        </div>
        <FieldGroup className="mt-3">
          <Field>
            <FieldLabel htmlFor="queue-search">Buscar</FieldLabel>
            <Input
              id="queue-search"
              type="search"
              value={query}
              onChange={(event) => onQuery(event.target.value)}
              placeholder="Nombre, teléfono o mensaje"
              autoComplete="off"
            />
          </Field>
          <Field>
            <FieldLabel htmlFor="queue-sede">Sede</FieldLabel>
            <Select
              value={sedeFilter || ALL}
              onValueChange={(value) => onSedeFilter(value === ALL ? "" : value)}
            >
              <SelectTrigger id="queue-sede" className="w-full">
                <SelectValue placeholder="Todas las sedes" />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem value={ALL}>Todas las sedes</SelectItem>
                  {sedes.map((sede) => (
                    <SelectItem key={sede.id} value={sede.id}>
                      {sede.name}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
          </Field>
          <Field>
            <FieldLabel htmlFor="queue-state">Estado</FieldLabel>
            <Select
              value={stateFilter || ALL}
              onValueChange={(value) => onStateFilter(value === ALL ? "" : value)}
            >
              <SelectTrigger id="queue-state" className="w-full">
                <SelectValue placeholder="Todas" />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  {STATE_FILTER_OPTIONS.map((option) => (
                    <SelectItem key={option.value || ALL} value={option.value || ALL}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
          </Field>
        </FieldGroup>
      </header>
      <Separator />
      <div className="min-h-0 flex-1 overflow-y-auto">
        {groups.length === 0 ? (
          <Empty className="border-0">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <InboxIcon />
              </EmptyMedia>
              <EmptyTitle>Nada en la cola</EmptyTitle>
              <EmptyDescription>Cambiá el filtro o esperá un hilo nuevo.</EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : (
          groups.map((group) => (
            <section key={group.id} className="border-b">
              <div className="sticky top-0 z-10 border-b bg-card px-4 pb-2.5 pt-3">
                <div className="flex items-baseline justify-between gap-2">
                  <h3 className={cn("text-xs font-semibold", GROUP_TONE[group.id])}>
                    {group.title}
                  </h3>
                  <span className="font-mono text-xs text-muted-foreground">{group.rows.length}</span>
                </div>
                <p className="mt-1 text-xs leading-snug text-muted-foreground">{group.hint}</p>
              </div>
              <ul className="pt-1">
                {group.rows.map((row) => (
                  <QueueRow
                    key={row.id}
                    row={row}
                    group={group.id}
                    selected={row.id === selectedId}
                    onSelect={onSelect}
                  />
                ))}
              </ul>
            </section>
          ))
        )}
      </div>
    </aside>
  );
}

function QueueRow({
  row,
  group,
  selected,
  onSelect,
}: {
  row: ConversationOut;
  group: QueueGroupId;
  selected: boolean;
  onSelect: (id: string) => void;
}) {
  const wait = formatWait(row.state_changed_at);
  const shout = group === "human" || group === "labwin";
  const rail =
    group === "human" ? "bg-human" : group === "labwin" ? "bg-destructive" : "bg-transparent";

  return (
    <li>
      <button
        type="button"
        onClick={() => onSelect(row.id)}
        className={cn(
          "relative flex w-full items-stretch gap-3 px-4 py-3 text-left hover:bg-muted",
          selected && "bg-card",
          !selected && group === "human" && "bg-human/10",
          !selected && group === "labwin" && "bg-destructive/10",
        )}
      >
        <span className={cn("absolute bottom-2 left-0 top-2 w-0.75", rail)} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <p className="truncate font-medium">{row.patient_name || formatPhone(row.wa_phone)}</p>
            <span
              className={cn(
                "tabular shrink-0 font-mono text-xs",
                shout
                  ? group === "labwin"
                    ? "text-destructive"
                    : "text-human"
                  : "text-muted-foreground",
              )}
            >
              {wait}
            </span>
          </div>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            {row.last_message || "Sin mensajes"}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <StateChip state={row.state} group={group} />
            {row.labwin_failed ? <Badge variant="destructive">Cargar a mano</Badge> : null}
            {row.sede_name ? (
              <span className="text-xs text-muted-foreground">{row.sede_name}</span>
            ) : null}
          </div>
        </div>
      </button>
    </li>
  );
}

function StateChip({ state, group }: { state: string; group: QueueGroupId }) {
  const variant =
    group === "human" ? "human" : group === "labwin" ? "destructive" : "outline";
  return <Badge variant={variant}>{stateLabel(state)}</Badge>;
}
