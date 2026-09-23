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
  if (!findings || findings.length === 0) return null;
  // Critical findings block the alta; they lead.
  const ordered = [...findings].sort(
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
    if (finding.item === "practice") return "Práctica no está en LabWin";
    if (finding.item === "insurer") return "Cobertura no cierra";
    if (finding.item === "photo_order") return "No acepta foto";
    return "Bloquea el alta";
  }
  if (finding.item === "doctor") return "Médico";
  return "Aviso";
}

function findingBody(finding: GateFinding): string {
  const detail = finding.detail ?? "";
  const practice = detail.match(/^practice '(.+)' not found in Nomen$/);
  if (practice) return `«${practice[1]}» no está en el nomenclador.`;
  if (detail === "no LabWin studies left after omitting administrative lines") {
    return "No queda ningún estudio LabWin después de omitir renglones administrativos.";
  }
  if (detail === "no coverage entry to match against ObraSoc") {
    return "No hay cobertura para cruzar con ObraSoc.";
  }
  const noCode = detail.match(/^(.+) has no labwin_code \(sheet Código LabWin and Código Mutual are empty\)$/);
  if (noCode) return `«${noCode[1]}» no tiene código LabWin.`;
  const missingCode = detail.match(/^labwin_code (.+) not found in ObraSoc$/);
  if (missingCode) return `El código LabWin ${missingCode[1]} no está en ObraSoc.`;
  const noPhoto = detail.match(/^(.+) does not accept photo orders$/);
  if (noPhoto) return `«${noPhoto[1]}» no acepta órdenes por foto.`;
  const doctorMissing = detail.match(/^doctor '(.+)' not found in Medicos$/);
  if (doctorMissing) return `«${doctorMissing[1]}» no está en Medicos.`;
  const doctorAmbiguous = detail.match(/^doctor '(.+)' matches several Medicos rows$/);
  if (doctorAmbiguous) return `«${doctorAmbiguous[1]}» coincide con varios registros.`;
  return detail;
}
