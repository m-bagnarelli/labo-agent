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
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  ItemFooter,
  ItemGroup,
  ItemTitle,
} from "@/components/ui/item";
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
  taken: "text-foreground",
  open: "text-muted-foreground",
  done: "text-ok",
};

const GROUP_BADGE: Record<QueueGroupId, "human" | "destructive" | "secondary" | "ok"> = {
  human: "human",
  labwin: "destructive",
  taken: "secondary",
  open: "secondary",
  done: "ok",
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
          groups.map((group, index) => (
            <section key={group.id}>
              {index > 0 ? <Separator /> : null}
              <div className="sticky top-0 z-10 bg-background px-4 py-2">
                <div className="flex items-center justify-between gap-2">
                  <h3
                    title={group.hint}
                    className={cn("text-sm font-medium", GROUP_TONE[group.id])}
                  >
                    {group.title}
                    <span className="sr-only">. {group.hint}</span>
                  </h3>
                  <Badge variant={GROUP_BADGE[group.id]}>{group.rows.length}</Badge>
                </div>
              </div>
              <ItemGroup className="px-1 pb-2">
                {group.rows.map((row) => (
                  <QueueRow
                    key={row.id}
                    row={row}
                    group={group.id}
                    selected={row.id === selectedId}
                    onSelect={onSelect}
                  />
                ))}
              </ItemGroup>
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
    group === "human" ? "bg-human" : group === "labwin" ? "bg-destructive" : null;

  return (
    <Item
      asChild
      size="sm"
      className={cn("relative px-4 hover:bg-muted", selected && "bg-muted")}
    >
      <button type="button" onClick={() => onSelect(row.id)}>
        {rail ? (
          <span className={cn("absolute bottom-2 left-0 top-2 w-0.75 rounded-full", rail)} />
        ) : null}
        <ItemContent className="min-w-0">
          <ItemTitle>{row.patient_name || formatPhone(row.wa_phone)}</ItemTitle>
          <ItemDescription className="line-clamp-1">
            {row.last_message || "Sin mensajes"}
          </ItemDescription>
        </ItemContent>
        <ItemActions>
          <span
            className={cn(
              "tabular font-mono text-xs",
              shout
                ? group === "labwin"
                  ? "text-destructive"
                  : "text-human"
                : "text-muted-foreground",
            )}
          >
            {wait}
          </span>
        </ItemActions>
        <ItemFooter>
          <div className="flex flex-wrap items-center gap-1.5">
            <StateChip state={row.state} group={group} />
            {row.labwin_failed ? <Badge variant="destructive">Cargar a mano</Badge> : null}
            {row.sede_name ? (
              <span className="text-xs text-muted-foreground">{row.sede_name}</span>
            ) : null}
          </div>
        </ItemFooter>
      </button>
    </Item>
  );
}

function StateChip({ state, group }: { state: string; group: QueueGroupId }) {
  const variant =
    group === "human" ? "human" : group === "labwin" ? "destructive" : "outline";
  return <Badge variant={variant}>{stateLabel(state)}</Badge>;
}
