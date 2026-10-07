import type { DossierOut } from "../lib/types";
import { DossierSection, Facts, MISSING } from "./DossierFacts";

export function DossierCoverage({ coverage, missing }: { coverage: DossierOut["coverage"]; missing: string[] }) {
  // The order's wording only when it differs from the sheet row it settled on.
  const read = coverage.read && coverage.read !== coverage.sheet ? coverage.read : null;
  const facts = coverage.particular
    ? [{ label: "Cobertura", value: "Particular" }]
    : missing.includes("insurer") && !coverage.sheet
      ? [{ label: "Cobertura", value: MISSING }]
      : [
        { label: "Planilla", value: coverage.sheet },
        { label: "En la orden", value: read },
        {
          label: "Cód. LabWin",
          value: coverage.labwin_code ? <span className="font-mono tabular">{coverage.labwin_code}</span> : null,
        },
      ];
  return (
    <DossierSection title="Cobertura">
      <Facts empty="Todavía sin cobertura." facts={facts} />
    </DossierSection>
  );
}
