import type { ConversationOut } from "../lib/types";
import { groupQueue, matchesQuery, type QueueGroupId } from "../lib/queue";
import { formatPhone, formatWait } from "../lib/time";

const STATE_FILTERS = [
  { value: "", label: "Todas" },
  { value: "DERIVADO_HUMANO", label: "Derivadas" },
  { value: "CONTROLADO_POR_HUMANO", label: "Tomadas" },
  { value: "EXTRAYENDO", label: "Extrayendo" },
  { value: "ELIGIENDO_SEDE", label: "Eligiendo sede" },
  { value: "CONFIRMANDO_ALTA", label: "Confirmando" },
  { value: "CONFIRMADA", label: "Confirmadas" },
];

type Props = {
  rows: ConversationOut[];
  selectedId: string | null;
  query: string;
  stateFilter: string;
  onQuery: (value: string) => void;
  onStateFilter: (value: string) => void;
  onSelect: (id: string) => void;
};

const GROUP_TONE: Record<QueueGroupId, string> = {
  human: "text-[var(--human)]",
  labwin: "text-[var(--fail)]",
  taken: "text-[var(--accent)]",
  open: "text-[var(--text-muted)]",
  done: "text-[var(--ok)]",
};

export function QueuePane({
  rows,
  selectedId,
  query,
  stateFilter,
  onQuery,
  onStateFilter,
  onSelect,
}: Props) {
  const visible = rows.filter((row) => matchesQuery(row, query));
  const groups = groupQueue(visible);
  const humanCount = visible.filter((row) => row.state === "DERIVADO_HUMANO" && !row.labwin_failed).length;
  const failCount = visible.filter((row) => row.labwin_failed).length;

  return (
    <aside className="flex h-full min-h-0 flex-col border-r border-[var(--line)] bg-[var(--bg)]">
      <header className="border-b border-[var(--line)] px-4 py-4">
        <div className="flex items-baseline justify-between">
          <h2 className="font-sans text-lg font-semibold">Cola</h2>
          <p className="font-mono text-[11px] text-[var(--text-faint)]">{visible.length}</p>
        </div>
        <p className="mt-1 text-xs text-[var(--text-muted)]">
          <span className="text-[var(--human)]">{humanCount} persona</span>
          <span className="mx-2 text-[var(--text-faint)]">/</span>
          <span className="text-[var(--fail)]">{failCount} a mano</span>
        </p>
        <label
          htmlFor="queue-search"
          className="mt-3 block text-[10px] font-medium uppercase tracking-[0.16em] text-[var(--text-faint)]"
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
          className="mt-1 w-full rounded-md border border-[var(--line)] bg-[var(--bg-raised)] px-3 py-2 text-sm outline-none placeholder:text-[var(--text-faint)] focus:border-[var(--line-strong)]"
        />
        <label
          htmlFor="queue-state"
          className="mt-2 block text-[10px] font-medium uppercase tracking-[0.16em] text-[var(--text-faint)]"
        >
          Estado
        </label>
        <select
          id="queue-state"
          value={stateFilter}
          onChange={(event) => onStateFilter(event.target.value)}
          className="mt-1 w-full rounded-md border border-[var(--line)] bg-[var(--bg-raised)] px-3 py-2 text-sm outline-none"
        >
          {STATE_FILTERS.map((option) => (
            <option key={option.value || "all"} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {groups.length === 0 ? (
          <p className="px-4 py-8 text-sm text-[var(--text-muted)]">Nada en la cola con ese filtro.</p>
        ) : (
          groups.map((group) => (
            <section key={group.id} className="border-b border-[var(--line)]">
              <div className="sticky top-0 z-10 flex items-center justify-between bg-[var(--bg)] px-4 py-2">
                <p className={`font-mono text-[10px] uppercase tracking-[0.18em] ${GROUP_TONE[group.id]}`}>
                  {group.title}
                </p>
                <span className="font-mono text-[10px] text-[var(--text-faint)]">{group.rows.length}</span>
              </div>
              <p className="px-4 pb-2 text-[11px] text-[var(--text-faint)]">{group.hint}</p>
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
    group === "human" ? "bg-[var(--human)]" : group === "labwin" ? "bg-[var(--fail)]" : "bg-transparent";
  const wash =
    group === "human" ? "bg-[var(--human-bg)]" : group === "labwin" ? "bg-[var(--fail-bg)]" : "";

  return (
    <li>
      <button
        type="button"
        onClick={() => onSelect(row.id)}
        className={`relative flex w-full items-stretch gap-3 px-4 py-3 text-left hover:bg-[var(--bg-hover)] ${
          selected ? "bg-[var(--bg-raised)]" : wash
        }`}
      >
        <span className={`absolute bottom-2 left-0 top-2 w-[3px] ${rail}`} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <p className="truncate font-medium">
              {row.patient_name || formatPhone(row.wa_phone)}
            </p>
            <span
              className={`tabular shrink-0 font-mono text-[11px] ${
                shout ? (group === "labwin" ? "text-[var(--fail)]" : "text-[var(--human)]") : "text-[var(--text-faint)]"
              }`}
            >
              {wait}
            </span>
          </div>
          <p className="mt-0.5 truncate text-xs text-[var(--text-muted)]">
            {row.last_message || "Sin mensajes"}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <StateChip state={row.state} group={group} />
            {row.labwin_failed ? (
              <span className="rounded bg-[var(--fail)] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-white">
                Cargar a mano
              </span>
            ) : null}
            {row.sede_name ? (
              <span className="text-[11px] text-[var(--text-faint)]">{row.sede_name}</span>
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
      ? "border-[var(--human)] text-[var(--human)]"
      : group === "labwin"
        ? "border-[var(--fail)] text-[var(--fail)]"
        : "border-[var(--line-strong)] text-[var(--text-muted)]";
  return (
    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${tone}`}>
      {state.replaceAll("_", " ")}
    </span>
  );
}
