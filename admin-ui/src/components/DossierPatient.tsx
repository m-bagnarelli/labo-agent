import type { DossierOut } from "../lib/types";
import { formatDocumentNumber } from "../lib/time";
import { DossierSection, Facts, MISSING } from "./DossierFacts";

// The vision names illegible fields by their extraction key.
const FIELD_LABELS: Record<string, string> = {
  patient_full_name: "nombre",
  document_type: "tipo de documento",
  document_number: "documento",
  birth_date: "nacimiento",
  insurer_name: "obra social",
  credential_number: "credencial",
  doctor_name: "médico",
  order_date: "fecha de la orden",
  practices: "prácticas",
};

type Props = {
  patient: DossierOut["patient"];
  missing: string[];
  illegible: string[];
};

export function DossierPatient({ patient, missing, illegible }: Props) {
  const documentLabel = patient.document_type && patient.document_type !== "DNI" ? patient.document_type : "DNI";
  return (
    <DossierSection title="Paciente">
      <Facts
        empty="Todavía no hay datos del paciente."
        facts={[
          { label: "Nombre", value: patient.name },
          {
            label: documentLabel,
            value: patient.document ? formatDocumentNumber(patient.document) : missing.includes("dni") ? MISSING : null,
          },
          { label: "Nacimiento", value: patient.birth_date },
          { label: "Credencial", value: patient.credential },
        ]}
      />
      {illegible.length > 0 ? (
        <p className="mt-2 text-xs text-muted-foreground">Ilegible en la orden: {illegible.map((field) => FIELD_LABELS[field] ?? field).join(", ")}</p>
      ) : null}
    </DossierSection>
  );
}
