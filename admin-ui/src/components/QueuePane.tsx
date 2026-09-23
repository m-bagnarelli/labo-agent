import { InboxIcon, SearchIcon } from "lucide-react";

import type { ConversationOut, SedeOut } from "../lib/types";
import { cn } from "@/lib/utils";
import { groupQueue, matchesQuery, type QueueGroupId } from "../lib/queue";
import { STATE_FILTER_OPTIONS, stateLabel } from "../lib/states";
import { formatPhone, formatWait } from "../lib/time";
import { Badge } from "@/components/ui/badge";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Item, ItemContent, ItemDescription, ItemGroup, ItemTitle } from "@/components/ui/item";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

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

const RAIL: Partial<Record<QueueGroupId, string>> = {
  human: "bg-human",
  labwin: "bg-destructive",
};

const WAIT_TONE: Record<QueueGroupId, string> = {
  human: "text-human",
  labwin: "text-destructive",
  taken: "text-muted-foreground",
  open: "text-muted-foreground",
  done: "text-muted-foreground",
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
      <header className="flex flex-col gap-3 px-4 pt-4 pb-3">
        <div className="flex items-baseline justify-between">
          <h2 className="font-heading text-base font-semibold">Conversaciones</h2>
          <p className="tabular font-mono text-xs text-muted-foreground">{visible.length}</p>
        </div>
        <FieldGroup className="gap-2">
          <Field>
            <FieldLabel htmlFor="queue-search" className="sr-only">
              Buscar
            </FieldLabel>
            <InputGroup>
              <InputGroupInput
                id="queue-search"
                type="search"
                value={query}
                onChange={(event) => onQuery(event.target.value)}
                placeholder="Nombre, teléfono o mensaje"
                autoComplete="off"
              />
              <InputGroupAddon align="inline-start">
                <SearchIcon />
              </InputGroupAddon>
            </InputGroup>
          </Field>
          <div className="grid grid-cols-2 gap-2">
            <Field>
              <FieldLabel htmlFor="queue-sede" className="sr-only">
                Sede
              </FieldLabel>
              <Select
                value={sedeFilter || ALL}
                onValueChange={(value) => onSedeFilter(value === ALL ? "" : value)}
              >
                <SelectTrigger id="queue-sede" size="sm" className="w-full">
                  <SelectValue placeholder="Sede: todas" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem value={ALL}>Sede: todas</SelectItem>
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
              <FieldLabel htmlFor="queue-state" className="sr-only">
                Estado
              </FieldLabel>
              <Select
                value={stateFilter || ALL}
                onValueChange={(value) => onStateFilter(value === ALL ? "" : value)}
              >
                <SelectTrigger id="queue-state" size="sm" className="w-full">
                  <SelectValue placeholder="Estado: todos" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    {STATE_FILTER_OPTIONS.map((option) => (
                      <SelectItem key={option.value || ALL} value={option.value || ALL}>
                        {option.value ? option.label : "Estado: todos"}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                </SelectContent>
              </Select>
            </Field>
          </div>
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
              <div className="sticky top-0 z-10 flex items-center justify-between gap-2 bg-background px-4 py-2">
                <Tooltip>
                  <TooltipTrigger asChild>
                    <h3 className={cn("w-fit text-sm font-medium", GROUP_TONE[group.id])}>
                      {group.title}
                      <span className="sr-only">. {group.hint}</span>
                    </h3>
                  </TooltipTrigger>
                  <TooltipContent side="right">
                    {group.hint}
                  </TooltipContent>
                </Tooltip>
                <Badge variant={GROUP_BADGE[group.id]}>{group.rows.length}</Badge>
              </div>
              <ItemGroup className="gap-1 px-2 pb-3 has-data-[size=sm]:gap-1">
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
  // The group already names the state; only "En curso" mixes several.
  const showState = group === "open";

  return (
    <Item
      asChild
      size="sm"
      variant={selected ? "outline" : "default"}
      className={cn(
        "relative px-3 hover:bg-muted/70",
        selected && "bg-card shadow-xs hover:bg-card",
      )}
    >
      <button type="button" aria-current={selected || undefined} onClick={() => onSelect(row.id)}>
        {RAIL[group] ? (
          <span
            aria-hidden
            className={cn("absolute top-2.5 bottom-2.5 left-0 w-0.75 rounded-full", RAIL[group])}
          />
        ) : null}
        <ItemContent className="min-w-0 gap-0.5">
          <div className="flex min-w-0 items-baseline justify-between gap-3">
            <ItemTitle className="min-w-0 truncate">
              {row.patient_name || formatPhone(row.wa_phone)}
            </ItemTitle>
            <span className={cn("tabular shrink-0 font-mono text-xs", WAIT_TONE[group])}>
              {wait}
            </span>
          </div>
          <ItemDescription className="line-clamp-1">
            {row.last_message || "Sin mensajes"}
          </ItemDescription>
          {showState || row.sede_name || row.labwin_failed ? (
            <div className="mt-1 flex flex-wrap items-center gap-1.5">
              {showState ? <Badge variant="outline">{stateLabel(row.state)}</Badge> : null}
              {row.labwin_failed && group !== "labwin" ? (
                <Badge variant="destructive">Cargar a mano</Badge>
              ) : null}
              {row.sede_name ? (
                <span className="text-xs text-muted-foreground">{row.sede_name}</span>
              ) : null}
            </div>
          ) : null}
        </ItemContent>
      </button>
    </Item>
  );
}
