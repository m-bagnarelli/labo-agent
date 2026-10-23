import type { DossierOut } from "../lib/types";
import { doctorStatusLabel, writeStatusLabel } from "../lib/states";
import { DossierSection, Facts, MISSING } from "./DossierFacts";
import { DossierFindings } from "./DossierFindings";

type Props = {
  alta: DossierOut["alta"];
  /** Gate findings once they are history (a done or finalized case). */
  pastFindings: DossierOut["findings"] | null;
  walkIn: boolean;
  missing: string[];
  /** One sede: the row would always say the same. */
  singleSede: boolean;
};

/** What reached LabWin, or will: protocol, write, sede, and the order's doctor and date. */
export function DossierAlta({ alta, pastFindings, walkIn, missing, singleSede }: Props) {
  const doctorNote = alta.doctor ? doctorStatusLabel(alta.doctor.status) : null;
  return (
    <DossierSection title="Alta en LabWin">
      <Facts
        empty={walkIn ? "Sin alta: se acerca a la sede." : "Todavía no hay alta."}
        facts={[
          // A walk-in never writes to LabWin (ADR 0060): it says so next to the sede.
          { label: "Alta", value: walkIn ? "Sin alta: se acerca a la sede." : null },
          {
            label: "Protocolo",
            value: alta.protocol ? <span className="font-mono tabular">{alta.protocol}</span> : null,
          },
          {
            label: "Estado",
            value: alta.write_status
              ? writeStatusLabel(alta.write_status)
              : !walkIn && !alta.protocol
                ? "Todavía sin alta"
                : null,
          },
          {
            label: "Sede",
            value: singleSede ? null : (alta.sede ?? (missing.includes("sede_id") ? MISSING : null)),
          },
          {
            label: "Médico",
            value: alta.doctor ? (
              <>
                {alta.doctor.name}
                {doctorNote ? <span className="block text-xs text-muted-foreground">{doctorNote}</span> : null}
              </>
            ) : null,
          },
          { label: "Fecha orden", value: alta.order_date },
        ]}
      />
      {pastFindings?.length ? <DossierFindings findings={pastFindings} className="px-0 pt-4 pb-0" /> : null}
    </DossierSection>
  );
}
