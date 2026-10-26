import { CircleAlertIcon, InfoIcon } from "lucide-react";

import type { GateFinding } from "../lib/types";
import { cn } from "@/lib/utils";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

export function DossierFindings({
  findings,
  className,
}: {
  findings: GateFinding[] | null | undefined;
  className?: string;
}) {
  // Practices are reviewed row by row in the dossier's practice picker (ADR 0073).
  const shown = (findings ?? []).filter((finding) => finding.item !== "practice");
  if (shown.length === 0) return null;
  // Critical findings block the alta; they lead.
  const ordered = shown.sort(
    (a, b) => Number(b.level === "critical") - Number(a.level === "critical"),
  );
  return (
    <section
      aria-label="Hallazgos de la validación"
      className={cn("flex flex-col gap-2 px-4 pb-4", className)}
    >
      {ordered.map((finding) => {
        const critical = finding.level === "critical";
        return (
          <Alert
            key={`${finding.level ?? ""}:${finding.item ?? ""}:${finding.detail ?? ""}`}
            variant={critical ? "destructive" : "default"}
          >
            {critical ? <CircleAlertIcon /> : <InfoIcon />}
            <AlertTitle>{findingTitle(finding)}</AlertTitle>
            <AlertDescription>{findingBody(finding)}</AlertDescription>
          </Alert>
        );
      })}
    </section>
  );
}

function findingTitle(finding: GateFinding): string {
  if (finding.level === "critical") {
    if (finding.item === "insurer") return "Cobertura no cierra";
    if (finding.item === "photo_order") return "No acepta foto";
    if (finding.item === "order_date") return "Orden vencida";
    return "Bloquea el alta";
  }
  if (finding.item === "doctor") return "Médico";
  return "Aviso";
}

function findingBody(finding: GateFinding): string {
  const detail = finding.detail ?? "";
  if (detail === "no coverage entry to match against ObraSoc") {
    return "No hay cobertura para cruzar con ObraSoc.";
  }
  const noCode = detail.match(/^(.+) has no labwin_code \(sheet Código LabWin and Código Mutual are empty\)$/);
  if (noCode) return `«${noCode[1]}» no tiene código LabWin.`;
  const missingCode = detail.match(/^labwin_code (.+) not found in ObraSoc$/);
  if (missingCode) return `El código LabWin ${missingCode[1]} no está en ObraSoc.`;
  const noPhoto = detail.match(/^(.+) does not accept photo orders$/);
  if (noPhoto) return `«${noPhoto[1]}» no acepta órdenes por foto.`;
  const expired = detail.match(/^order dated (\d{4})-(\d{2})-(\d{2}) is past (.+)'s (\d+) days$/);
  if (expired) {
    const [, year, month, day, insurer, days] = expired;
    return `La orden es del ${day}/${month}/${year} y «${insurer}» la acepta hasta ${days} días.`;
  }
  const doctorMissing = detail.match(/^doctor '(.+)' not found in Medicos$/);
  if (doctorMissing) return `«${doctorMissing[1]}» no está en Medicos.`;
  const doctorAmbiguous = detail.match(/^doctor '(.+)' matches several Medicos rows$/);
  if (doctorAmbiguous) return `«${doctorAmbiguous[1]}» coincide con varios registros.`;
  return detail;
}
