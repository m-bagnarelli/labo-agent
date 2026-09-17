import type { OrderExtraction } from "../lib/types";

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

export function DossierExtraction({ extraction }: { extraction: OrderExtraction }) {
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
              <li key={`${practice.abbreviation ?? ""}:${practice.name}`} className="flex gap-2">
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
