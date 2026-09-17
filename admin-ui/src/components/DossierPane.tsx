import type { ConversationDetailOut, GateFinding, OrderExtraction, ValidatedData } from "../lib/types";
import { formatPhone, formatWait } from "../lib/time";

type Props = {
  detail: ConversationDetailOut | null;
};

const EXTRACTION_FIELDS: { key: keyof OrderExtraction; label: string }[] = [
  { key: "patient_full_name", label: "Nombre" },
  { key: "document_type", label: "Tipo doc." },
  { key: "document_number", label: "Documento" },
  { key: "birth_date", label: "Nacimiento" },
  { key: "insurer_name", label: "Obra social" },
  { key: "credential_number", label: "Credencial" },
  { key: "doctor_name", label: "Médico" },
  { key: "order_date", label: "Fecha orden" },
];

export function DossierPane({ detail }: Props) {
  if (!detail) {
    return (
      <aside className="flex h-full items-center justify-center border-l border-[var(--line)] bg-[var(--bg)] text-sm text-[var(--text-muted)]">
        El expediente aparece cuando abrís un hilo.
      </aside>
    );
  }

  const extraction = detail.order?.extraction ?? null;
  const validated = detail.order?.validated_data ?? null;

  return (
    <aside className="flex h-full min-h-0 flex-col overflow-y-auto border-l border-[var(--line)] bg-[var(--bg)]">
      <header className="border-b border-[var(--line)] px-4 py-4">
        <h2 className="font-sans text-lg font-semibold">Expediente</h2>
        <p className="mt-1 font-mono text-[11px] text-[var(--text-faint)]">{formatPhone(detail.wa_phone)}</p>
        <div className="mt-3 flex flex-wrap gap-1.5">
          <Badge>{detail.state.replaceAll("_", " ")}</Badge>
          <Badge tone={detail.labwin_backend === "mock" ? "accent" : "plain"}>
            {`LabWin ${detail.labwin_backend}`}
          </Badge>
          {detail.labwin_write_status ? (
            <Badge
              tone={
                detail.labwin_write_status === "failed"
                  ? "fail"
                  : detail.labwin_write_status === "success"
                    ? "ok"
                    : "plain"
              }
            >
              {statusLabel(detail.labwin_write_status)}
            </Badge>
          ) : null}
        </div>
        <p className="mt-2 text-xs text-[var(--text-muted)]">
          En este estado hace {formatWait(detail.state_changed_at)}
          {detail.sede_name ? ` · ${detail.sede_name}` : ""}
        </p>
      </header>

      {detail.labwin_error ? (
        <section className="border-b border-[var(--fail)] bg-[var(--fail-bg)] px-4 py-3 text-sm">
          <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--fail)]">Error LabWin</p>
          <p className="mt-1">{detail.labwin_error}</p>
        </section>
      ) : null}

      {detail.order ? (
        <section className="border-b border-[var(--line)] px-4 py-4">
          <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--text-faint)]">Orden</p>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            estado {detail.order.status}
            {detail.order.labwin_numero ? ` · protocolo ${detail.order.labwin_numero}` : ""}
            {detail.order.labwin_sucursal ? ` · ${detail.order.labwin_sucursal}` : ""}
          </p>
        </section>
      ) : (
        <section className="px-4 py-4 text-sm text-[var(--text-muted)]">Todavía no hay orden en este hilo.</section>
      )}

      {extraction ? <ExtractionBlock extraction={extraction} /> : null}
      {validated ? <GatesBlock data={validated} /> : null}
    </aside>
  );
}

function ExtractionBlock({ extraction }: { extraction: OrderExtraction }) {
  const practices = extraction.practices ?? [];
  const unread = extraction.unread_practice_count ?? 0;
  return (
    <section className="border-b border-[var(--line)] px-4 py-4">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--text-faint)]">Lectura</p>
      <dl className="mt-3 space-y-2">
        {EXTRACTION_FIELDS.map(({ key, label }) => {
          const value = extraction[key];
          if (typeof value !== "string" || !value) return null;
          return (
            <div key={key} className="grid grid-cols-[92px_1fr] gap-2 text-sm">
              <dt className="text-[var(--text-faint)]">{label}</dt>
              <dd>{value}</dd>
            </div>
          );
        })}
      </dl>
      <div className="mt-4">
        <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--text-faint)]">
          Prácticas leídas
        </p>
        {practices.length === 0 ? (
          <p className="mt-2 text-sm text-[var(--text-muted)]">Ninguna práctica leída.</p>
        ) : (
          <ol className="mt-2 space-y-1 text-sm">
            {practices.map((practice, index) => (
              <li key={`${practice.name}-${index}`} className="flex gap-2">
                <span className="font-mono text-[var(--text-faint)]">{index + 1}.</span>
                <span>
                  {practice.name}
                  {practice.abbreviation ? (
                    <span className="ml-2 font-mono text-[11px] text-[var(--text-faint)]">
                      {practice.abbreviation}
                    </span>
                  ) : null}
                </span>
              </li>
            ))}
          </ol>
        )}
        {unread > 0 ? (
          <p className="mt-3 rounded-md bg-[var(--human-bg)] px-2 py-2 text-xs text-[var(--human)]">
            {unread} renglón{unread === 1 ? "" : "es"} sin leer — se confirma en el mostrador. No se adivina.
          </p>
        ) : null}
        {extraction.illegible_fields && extraction.illegible_fields.length > 0 ? (
          <p className="mt-2 text-xs text-[var(--text-faint)]">
            Ilegible: {extraction.illegible_fields.join(", ")}
          </p>
        ) : null}
      </div>
    </section>
  );
}

function GatesBlock({ data }: { data: ValidatedData }) {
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
            {data.practices.map((practice, index) => (
              <li key={index}>{formatRecord(practice)}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {findings.length > 0 ? (
        <ul className="mt-4 space-y-2">
          {findings.map((finding, index) => (
            <FindingRow key={index} finding={finding} />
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

function statusLabel(status: string): string {
  if (status === "success") return "write ok";
  if (status === "failed") return "write failed";
  if (status === "dry_run") return "dry run";
  return status;
}

function Badge({
  children,
  tone = "plain",
}: {
  children: string;
  tone?: "plain" | "accent" | "fail" | "ok";
}) {
  const cls =
    tone === "accent"
      ? "border-[var(--accent)] text-[var(--accent-fg)] bg-[var(--accent)]"
      : tone === "fail"
        ? "border-[var(--fail)] text-[var(--fail)]"
        : tone === "ok"
          ? "border-[var(--ok)] text-[var(--ok)]"
          : "border-[var(--line-strong)] text-[var(--text-muted)]";
  return (
    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${cls}`}>
      {children}
    </span>
  );
}
