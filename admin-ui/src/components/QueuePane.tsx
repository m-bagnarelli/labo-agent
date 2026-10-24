import { InboxIcon, SearchIcon } from "lucide-react";

import type { ConversationOut, QueueFilter, SedeOut } from "../lib/types";
import { cn } from "@/lib/utils";
import { QUEUE_FILTER_OPTIONS, groupQueue, matchesQuery, type QueueGroupId } from "../lib/queue";
import { stateLabel } from "../lib/states";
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
  groupFilter: QueueFilter | null;
  sedeFilter: string;
  sedes: SedeOut[];
  onQuery: (value: string) => void;
  onGroupFilter: (value: QueueFilter | null) => void;
  onSedeFilter: (value: string) => void;
  onSelect: (id: string) => void;
  /** The logged-in operator: splits «Tomadas por vos» from «Tomadas por otros». */
  myId: string | null;
};

const ALL = "__all__";

const GROUP_TONE: Record<QueueGroupId, string> = {
  human: "text-human",
  preingreso: "text-human",
  labwin: "text-destructive",
  mine: "text-muted-foreground",
  others: "text-muted-foreground",
  open: "text-muted-foreground",
  closed: "text-muted-foreground",
};

const GROUP_DOT: Record<QueueGroupId, string> = {
  human: "bg-human",
  preingreso: "bg-human",
  labwin: "bg-destructive",
  mine: "bg-foreground",
  others: "bg-muted-foreground",
  open: "bg-border",
  closed: "bg-ok",
};

const WAIT_TONE: Record<QueueGroupId, string> = {
  human: "text-human",
  preingreso: "text-human",
  labwin: "text-destructive",
  mine: "text-muted-foreground",
  others: "text-muted-foreground",
  open: "text-muted-foreground",
  closed: "text-muted-foreground",
};

export function QueuePane({
  rows,
  selectedId,
  query,
  groupFilter,
  sedeFilter,
  sedes,
  onQuery,
  onGroupFilter,
  onSedeFilter,
  onSelect,
  myId,
}: Props) {
  // One sede (or the list still loading): nothing to filter by, and every row would name the same sede.
  const multiSede = sedes.length > 1;
  const selectedSede = sedes.find((sede) => sede.id === sedeFilter);
  const visible = rows.filter((row) => {
    if (!matchesQuery(row, query)) return false;
    if (!selectedSede) return true;
    return row.sede_name === selectedSede.name;
  });
  const groups = groupQueue(visible, myId);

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
                placeholder="Buscar nombre, teléfono o mensaje"
                autoComplete="off"
              />
              <InputGroupAddon align="inline-start">
                <SearchIcon />
              </InputGroupAddon>
            </InputGroup>
          </Field>
          <div className={cn("grid gap-2", multiSede && "grid-cols-2")}>
            {multiSede ? (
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
            ) : null}
            <Field>
              <FieldLabel htmlFor="queue-state" className="sr-only">
                Estado
              </FieldLabel>
              <Select
                value={groupFilter ?? ALL}
                onValueChange={(value) => onGroupFilter(value === ALL ? null : (value as QueueFilter))}
              >
                <SelectTrigger id="queue-state" size="sm" className="w-full">
                  <SelectValue placeholder="Estado: todos" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem value={ALL}>Estado: todos</SelectItem>
                    {QUEUE_FILTER_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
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
          groups.map((group) => (
            <section key={group.id}>
              <div className="sticky top-0 z-10 flex h-9 items-center gap-2 bg-background px-4">
                <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", GROUP_DOT[group.id])} />
                <Tooltip>
                  <TooltipTrigger asChild>
                    <h3
                      className={cn(
                        "w-fit text-[11px] font-medium tracking-wider uppercase",
                        GROUP_TONE[group.id],
                      )}
                    >
                      {group.title}
                      <span className="sr-only">. {group.hint}</span>
                    </h3>
                  </TooltipTrigger>
                  <TooltipContent side="right">
                    {group.hint}
                  </TooltipContent>
                </Tooltip>
                <span className="tabular ml-auto font-mono text-xs text-muted-foreground">{group.rows.length}</span>
              </div>
              <ItemGroup className="gap-0.5 px-2 pb-3 has-data-[size=sm]:gap-0.5">
                {group.rows.map((row) => (
                  <QueueRow
                    key={row.id}
                    row={row}
                    group={group.id}
                    showSede={multiSede}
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
  showSede,
  selected,
  onSelect,
}: {
  row: ConversationOut;
  group: QueueGroupId;
  showSede: boolean;
  selected: boolean;
  onSelect: (id: string) => void;
}) {
  const wait = formatWait(row.state_changed_at);

  return (
    <Item
      asChild
      size="sm"
      className={cn("px-2.5 hover:bg-muted/60", selected && "bg-muted hover:bg-muted")}
    >
      <button type="button" aria-current={selected || undefined} onClick={() => onSelect(row.id)}>
        <ItemContent className="min-w-0 gap-0.5">
          <div className="flex min-w-0 items-baseline justify-between gap-3">
            <ItemTitle className={cn("min-w-0 truncate", selected && "font-semibold")}>
              {row.patient_name || formatPhone(row.wa_phone)}
            </ItemTitle>
            <span className={cn("tabular shrink-0 font-mono text-xs", WAIT_TONE[group])}>
              {wait}
            </span>
          </div>
          <ItemDescription className="line-clamp-1">
            {row.last_message || "Sin mensajes"}
          </ItemDescription>
          <RowMeta row={row} group={group} showSede={showSede} />
        </ItemContent>
      </button>
    </Item>
  );
}

/** The row's last line: «Sin responder», «Cargar a mano», who has it, sede, state. */
function RowMeta({ row, group, showSede }: { row: ConversationOut; group: QueueGroupId; showSede: boolean }) {
  // The group already names the state; only "En curso" mixes several.
  const showState = group === "open";
  const taken = group === "mine" || group === "others";
  // «Tomadas por otros»: who has each one (ADR 0085).
  const holder = group === "others" ? (row.controlled_by?.display_name ?? "sin operador") : null;
  // A taken conversation whose patient is waiting: the bot stays silent, so only a person answers.
  const unanswered = taken ? (row.awaiting_reply_since ?? null) : null;
  const loadByHand = row.labwin_failed && group !== "labwin";
  const text = [holder, showSede ? row.sede_name : null, showState ? stateLabel(row.state) : null]
    .filter(Boolean)
    .join(" · ");
  if (!unanswered && !loadByHand && !text) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
      {unanswered ? <Badge variant="human">Sin responder · {formatWait(unanswered)}</Badge> : null}
      {loadByHand ? <Badge variant="destructive">Cargar a mano</Badge> : null}
      {text ? <span>{text}</span> : null}
    </div>
  );
}
