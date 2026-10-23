import { TriangleAlertIcon } from "lucide-react";

import type { DossierStudy } from "../lib/types";
import { studyStatusLabel } from "../lib/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { DossierSection } from "./DossierFacts";

type Props = {
  studies: DossierStudy[];
  /** Lines vision saw but could not read: only the photo has them. */
  unreadLines: number;
  fromOrder: boolean;
  /** An open case; on a closed one a line the bot could not resolve is history, not a to-do. */
  live: boolean;
  missing: string[];
};

/**
 * Each line of the order as the doctor wrote it, and the LabWin practices it became (ADR 0079/0080). A line
 * whose practices came with an earlier one says so: LabWin gets each practice once.
 */
export function DossierStudies({ studies, unreadLines, fromOrder, live, missing }: Props) {
  return (
    <DossierSection title="Estudios">
      {studies.length === 0 ? (
        <p className="mt-2 text-sm text-pretty text-muted-foreground">
          {emptyText(fromOrder, missing)}
        </p>
      ) : (
        <ol className="mt-3 flex flex-col gap-2 text-sm">
          {studies.map((study) => (
            // One row per line: what the order says, then its state or practices; wraps only when it must.
            <li key={study.as_written} className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className={study.status === "removed" ? "text-muted-foreground line-through" : "font-medium"}>
                {study.as_written}
              </span>
              {study.status !== "resolved" ? (
                <Badge variant={badgeVariant(study.status, live)}>{studyStatusLabel(study.status, live)}</Badge>
              ) : null}
              <StudyPractices study={study} />
            </li>
          ))}
        </ol>
      )}
      {unreadLines > 0 ? (
        <Alert variant="warning" className="mt-3">
          <TriangleAlertIcon />
          <AlertTitle>
            {unreadLines === 1 ? "1 renglón de la orden sin leer" : `${unreadLines} renglones de la orden sin leer`}
          </AlertTitle>
          <AlertDescription>
            {unreadLines === 1 ? "Verificá en la foto qué estudio pide." : "Verificá en la foto qué estudios piden."}
          </AlertDescription>
        </Alert>
      ) : null}
    </DossierSection>
  );
}

function emptyText(fromOrder: boolean, missing: string[]): string {
  if (missing.includes("has_order")) return "Todavía no dijo si tiene orden.";
  if (missing.includes("order_photo")) return "Falta la foto de la orden.";
  if (missing.includes("practices")) return "Falta qué estudio se hace.";
  return fromOrder ? "Ninguna práctica leída de la orden." : "Todavía sin estudios.";
}

function StudyPractices({ study }: { study: DossierStudy }) {
  // Candidates are picked in «Elegí la práctica»; a removed line has none.
  if (study.status !== "resolved" && study.status !== "included") return null;
  const practices = study.practices.filter((p) => p.abbreviation);
  if (practices.length === 0) return null;
  if (study.status === "included") {
    return (
      <p className="font-mono text-xs text-muted-foreground">{practices.map((p) => p.abbreviation).join(" · ")}</p>
    );
  }
  return (
    <ul className="flex flex-wrap gap-1">
      {practices.map((p) => (
        <li
          key={p.abbreviation}
          className="inline-flex min-h-5.5 items-center gap-1.5 rounded-md border bg-muted/40 px-1.5 py-0.5 text-xs"
        >
          {p.name}
          <span className="font-mono text-muted-foreground">{p.abbreviation}</span>
        </li>
      ))}
    </ul>
  );
}

function badgeVariant(status: DossierStudy["status"], live: boolean): "human" | "outline" | "secondary" {
  if (live && (status === "to_resolve" || status === "not_in_nomen")) return "human";
  if (status === "included") return "secondary";
  return "outline";
}
