import type { GateFinding, OrderExtraction } from "../lib/types";
import { formatDocumentNumber } from "../lib/time";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { DossierFindings } from "./DossierFindings";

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

export function DossierExtraction({
  extraction,
  findings,
}: {
  extraction: OrderExtraction;
  findings?: GateFinding[] | null;
}) {
  const practices = extraction.practices ?? [];
  const unread = extraction.unread_practice_count ?? 0;
  return (
    <section className="px-4 py-4">
      <h3 className="font-heading text-sm font-semibold">Lectura</h3>
      <dl className="mt-3 flex flex-col gap-2">
        {EXTRACTION_FIELDS.map(({ key, label }) => {
          const value = extraction[key];
          if (typeof value !== "string" || !value) return null;
          const display = key === "document_number" ? formatDocumentNumber(value) : value;
          return (
            <div key={key} className="grid grid-cols-[92px_1fr] gap-2 text-sm">
              <dt className="text-muted-foreground">{label}</dt>
              <dd>{display}</dd>
            </div>
          );
        })}
      </dl>
      <div className="mt-4">
        <h4 className="text-xs font-medium text-muted-foreground">Prácticas leídas</h4>
        {practices.length === 0 ? (
          <p className="mt-2 text-sm text-muted-foreground">Ninguna práctica leída.</p>
        ) : (
          <ol className="mt-2 flex flex-col gap-1 text-sm">
            {practices.map((practice, index) => (
              <li key={`${practice.abbreviation ?? ""}:${practice.name}`} className="flex gap-2">
                <span className="font-mono text-muted-foreground">{index + 1}.</span>
                <span>
                  {practice.name}
                  {practice.abbreviation ? (
                    <span className="ml-2 font-mono text-xs text-muted-foreground">
                      {practice.abbreviation}
                    </span>
                  ) : null}
                </span>
              </li>
            ))}
          </ol>
        )}
        {unread > 0 ? (
          <Alert className="mt-3">
            <AlertDescription>
              {unread} {unread === 1 ? "renglón" : "renglones"} sin leer — se confirma en el mostrador. No se
              adivina.
            </AlertDescription>
          </Alert>
        ) : null}
        {extraction.illegible_fields && extraction.illegible_fields.length > 0 ? (
          <p className="mt-2 text-xs text-muted-foreground">
            Ilegible: {extraction.illegible_fields.join(", ")}
          </p>
        ) : null}
      </div>
      <DossierFindings findings={findings} className="px-0 pt-4 pb-0" />
    </section>
  );
}
