import type { GateFinding, ValidatedData } from "../lib/types";

export function DossierGates({ data }: { data: ValidatedData }) {
  const findings = data.report ?? [];
  return (
    <section className="px-4 py-4">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--text-faint)]">
        Compuertas
      </p>
      {data.mutual ? <Kv label="Mutual" value={formatRecord(data.mutual)} /> : null}
      {data.doctor ? <Kv label="Médico" value={formatRecord(data.doctor)} /> : null}
      {typeof data.photo_order_accepted === "boolean" ? (
        <Kv label="Acepta foto" value={data.photo_order_accepted ? "sí" : "no"} />
      ) : null}
      {data.practices && data.practices.length > 0 ? (
        <div className="mt-3">
          <p className="text-xs text-[var(--text-faint)]">Prácticas resueltas</p>
          <ul className="mt-1 space-y-1 text-sm">
            {data.practices.map((practice) => (
              <li key={formatRecord(practice)}>{formatRecord(practice)}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {findings.length > 0 ? (
        <ul className="mt-4 space-y-2">
          {findings.map((finding) => (
            <FindingRow
              key={`${finding.level ?? ""}:${finding.item ?? ""}:${finding.detail ?? ""}`}
              finding={finding}
            />
          ))}
        </ul>
      ) : (
        <p className="mt-3 text-xs text-[var(--text-muted)]">Sin findings en el reporte.</p>
      )}
    </section>
  );
}

function FindingRow({ finding }: { finding: GateFinding }) {
  const critical = finding.level === "critical";
  return (
    <li
      className={`rounded-md border-l-2 px-2 py-2 text-xs ${
        critical
          ? "border-[var(--fail)] bg-[var(--fail-bg)]"
          : "border-[var(--human)] bg-[var(--human-bg)]"
      }`}
    >
      <p className="font-mono uppercase tracking-wide">{finding.level ?? "finding"}</p>
      <p className="mt-1">{finding.detail}</p>
    </li>
  );
}

function Kv({ label, value }: { label: string; value: string }) {
  return (
    <p className="mt-2 text-sm">
      <span className="text-[var(--text-faint)]">{label}: </span>
      {value}
    </p>
  );
}

function formatRecord(value: Record<string, unknown>): string {
  return Object.entries(value)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => `${k} ${String(v)}`)
    .join(" · ");
}
