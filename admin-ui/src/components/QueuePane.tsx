import type { ConversationOut, SedeOut } from "../lib/types";
import { groupQueue, matchesQuery, type QueueGroupId } from "../lib/queue";
import { STATE_FILTER_OPTIONS, stateLabel } from "../lib/states";
import { formatPhone, formatWait } from "../lib/time";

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

const GROUP_TONE: Record<QueueGroupId, string> = {
  human: "text-(--human)",
  labwin: "text-(--fail)",
  taken: "text-(--group-taken)",
  open: "text-(--group-open)",
  done: "text-(--ok)",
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
  const derivedCount = visible.filter((row) => row.state === "DERIVADO_HUMANO").length;
  const takenCount = visible.filter((row) => row.state === "CONTROLADO_POR_HUMANO").length;
  const showCounts = derivedCount > 0 || takenCount > 0;

  return (
    <aside className="flex h-full min-h-0 flex-col border-r border-(--line) bg-(--bg)">
      <header className="border-b border-(--line) px-4 py-4">
        <div className="flex items-baseline justify-between">
          <h2 className="font-sans text-lg font-semibold">Conversaciones</h2>
          <p className="font-mono text-[11px] text-(--text-faint)">{visible.length}</p>
        </div>
        {showCounts ? (
          <p className="mt-1 text-xs text-(--text-muted)">
            {derivedCount > 0 ? `${derivedCount} derivadas` : null}
            {derivedCount > 0 && takenCount > 0 ? " · " : null}
            {takenCount > 0 ? `${takenCount} tomadas` : null}
          </p>
        ) : null}
        <label
          htmlFor="queue-search"
          className="mt-3 block text-[10px] font-medium uppercase tracking-[0.16em] text-(--text-faint)"
        >
          Buscar
        </label>
        <input
          id="queue-search"
          type="search"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          placeholder="Nombre, teléfono o mensaje"
          autoComplete="off"
          className="mt-1 w-full rounded-md border border-(--line) bg-(--bg-raised) px-3 py-2 text-sm outline-none placeholder:text-(--text-faint) focus:border-(--line-strong)"
        />
        <label
          htmlFor="queue-sede"
          className="mt-2 block text-[10px] font-medium uppercase tracking-[0.16em] text-(--text-faint)"
        >
          Sede
        </label>
        <select
          id="queue-sede"
          name="sede"
          value={sedeFilter}
          onChange={(event) => onSedeFilter(event.target.value)}
          className="mt-1 w-full rounded-md border border-(--line) bg-(--bg-raised) px-3 py-2 text-sm outline-none"
        >
          <option value="">Todas las sedes</option>
          {sedes.map((sede) => (
            <option key={sede.id} value={sede.id}>
              {sede.name}
            </option>
          ))}
        </select>
        <label
          htmlFor="queue-state"
          className="mt-2 block text-[10px] font-medium uppercase tracking-[0.16em] text-(--text-faint)"
        >
          Estado
        </label>
        <select
          id="queue-state"
          name="state"
          value={stateFilter}
          onChange={(event) => onStateFilter(event.target.value)}
          className="mt-1 w-full rounded-md border border-(--line) bg-(--bg-raised) px-3 py-2 text-sm outline-none"
        >
          {STATE_FILTER_OPTIONS.map((option) => (
            <option key={option.value || "all"} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {groups.length === 0 ? (
          <p className="px-4 py-8 text-sm text-(--text-muted)">Nada en la cola con ese filtro.</p>
        ) : (
          groups.map((group) => (
            <section key={group.id} className="border-b border-(--line)">
              <div className="sticky top-0 z-10 flex items-center justify-between bg-(--bg) px-4 py-2">
                <p
                  className={`font-mono text-[10px] font-semibold uppercase tracking-[0.18em] ${GROUP_TONE[group.id]}`}
                >
                  {group.title}
                </p>
                <span className="font-mono text-[10px] text-(--text-faint)">{group.rows.length}</span>
              </div>
              <p className="px-4 pb-2 text-[11px] text-(--text-faint)">{group.hint}</p>
              <ul>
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
    group === "human" ? "bg-(--human)" : group === "labwin" ? "bg-(--fail)" : "bg-transparent";
  const wash =
    group === "human" ? "bg-(--human-bg)" : group === "labwin" ? "bg-(--fail-bg)" : "";

  return (
    <li>
      <button
        type="button"
        onClick={() => onSelect(row.id)}
        className={`relative flex w-full items-stretch gap-3 px-4 py-3 text-left hover:bg-(--bg-hover) ${
          selected ? "bg-(--bg-raised)" : wash
        }`}
      >
        <span className={`absolute bottom-2 left-0 top-2 w-0.75 ${rail}`} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <p className="truncate font-medium">
              {row.patient_name || formatPhone(row.wa_phone)}
            </p>
            <span
              className={`tabular shrink-0 font-mono text-[11px] ${
                shout ? (group === "labwin" ? "text-(--fail)" : "text-(--human)") : "text-(--text-faint)"
              }`}
            >
              {wait}
            </span>
          </div>
          <p className="mt-0.5 truncate text-xs text-(--text-muted)">
            {row.last_message || "Sin mensajes"}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <StateChip state={row.state} group={group} />
            {row.labwin_failed ? (
              <span className="rounded bg-(--fail) px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-white">
                Cargar a mano
              </span>
            ) : null}
            {row.sede_name ? (
              <span className="text-[11px] text-(--text-faint)">{row.sede_name}</span>
            ) : null}
          </div>
        </div>
      </button>
    </li>
  );
}

function StateChip({ state, group }: { state: string; group: QueueGroupId }) {
  const tone =
    group === "human"
      ? "border-(--human) text-(--human)"
      : group === "labwin"
        ? "border-(--fail) text-(--fail)"
        : "border-(--line-strong) text-(--text-muted)";
  return (
    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${tone}`}>
      {stateLabel(state)}
    </span>
  );
}
