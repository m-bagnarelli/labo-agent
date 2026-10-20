import { CircleCheckIcon, FolderOpenIcon, HourglassIcon } from "lucide-react";

import type { AdminClient, ConversationDetailOut, PracticeChoice } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Separator } from "@/components/ui/separator";
import { DossierAlta } from "./DossierAlta";
import { DossierCoverage } from "./DossierCoverage";
import { DossierSection, PendingFacts } from "./DossierFacts";
import { DossierFindings } from "./DossierFindings";
import { CaseResolution, DossierHeader, LabwinError } from "./DossierHeader";
import { DossierPatient } from "./DossierPatient";
import { DossierPractices } from "./DossierPractices";
import { DossierStudies } from "./DossierStudies";

// A close shown on a case that is handed off again would read as current.
const HANDED_OFF = new Set(["DERIVADO_HUMANO", "CONTROLADO_POR_HUMANO"]);

type Props = {
  detail: ConversationDetailOut | null;
  client: AdminClient;
  busy: boolean;
  /** After the operator resolved practices: whether the bot already resumed. */
  notice: string | null;
  onResolvePractices: (choices: PracticeChoice[], removed: string[], remember: string[]) => Promise<boolean>;
};

export function DossierPane({ detail, client, busy, notice, onResolvePractices }: Props) {
  if (!detail) {
    return (
      <aside className="flex h-full min-h-0 items-center justify-center border-l bg-background">
        <Empty className="border-0">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <FolderOpenIcon />
            </EmptyMedia>
            <EmptyTitle>Sin expediente</EmptyTitle>
            <EmptyDescription>El expediente aparece cuando abrís un hilo.</EmptyDescription>
          </EmptyHeader>
        </Empty>
      </aside>
    );
  }

  const resolution = detail.resolution && !HANDED_OFF.has(detail.state) ? detail.resolution : null;
  const dossier = detail.dossier;
  const walkIn = dossier?.kind === "estudio_sin_orden";

  return (
    <aside className="flex h-full min-h-0 flex-col overflow-y-auto border-l bg-background">
      <DossierHeader />
      {/* What asks for the operator leads; the topics below are the case as it stands (ADR 0080). */}
      {detail.labwin_error ? <LabwinError message={detail.labwin_error} /> : null}
      {notice ? (
        <div className="px-4 pt-4" aria-live="polite">
          <Alert>
            <CircleCheckIcon />
            <AlertTitle>Prácticas resueltas</AlertTitle>
            <AlertDescription>{notice}</AlertDescription>
          </Alert>
        </div>
      ) : null}
      {resolution ? <CaseResolution resolution={resolution} /> : null}
      {detail.practices_to_resolve?.length ? (
        <DossierPractices
          key={detail.id}
          conversationId={detail.id}
          practices={detail.practices_to_resolve}
          client={client}
          busy={busy}
          onSubmit={onResolvePractices}
        />
      ) : null}
      {dossier?.live ? (
        <DossierFindings findings={dossier.findings} className={detail.labwin_error ? "pt-4" : undefined} />
      ) : null}
      <Separator />
      {dossier?.kind ? (
        <>
          <DossierPatient patient={dossier.patient} missing={dossier.missing} illegible={dossier.alta.illegible} />
          <Separator />
          <DossierCoverage coverage={dossier.coverage} missing={dossier.missing} />
          <Separator />
          <DossierStudies
            studies={dossier.studies}
            unreadLines={dossier.alta.unread_lines}
            fromOrder={!walkIn}
            live={dossier.live}
            missing={dossier.missing}
          />
          <Separator />
          <DossierAlta
            alta={dossier.alta}
            pastFindings={dossier.live ? null : dossier.findings}
            walkIn={walkIn}
            missing={dossier.missing}
          />
        </>
      ) : (
        <DossierWaiting sede={detail.sede_name} />
      )}
    </aside>
  );
}

/** No request yet: the dossier's sections with their places kept, so the operator knows what comes and the
 * pane does not jump when it does. Static on purpose: a pulsing skeleton would read as loading. */
function DossierWaiting({ sede }: { sede: string | null }) {
  return (
    <>
      <div className="px-4 pt-4 pb-1">
        <Alert>
          <HourglassIcon />
          <AlertTitle>Esperando el pedido</AlertTitle>
          <AlertDescription>
            El expediente se completa cuando el paciente manda la orden o pide un estudio.
          </AlertDescription>
        </Alert>
      </div>
      <DossierSection title="Paciente">
        <PendingFacts
          facts={[
            { label: "Nombre", value: null },
            { label: "DNI", value: null },
            { label: "Nacimiento", value: null },
            { label: "Credencial", value: null },
          ]}
        />
      </DossierSection>
      <Separator />
      <DossierSection title="Cobertura">
        <PendingFacts facts={[{ label: "Cobertura", value: null }]} />
      </DossierSection>
      <Separator />
      <DossierSection title="Estudios">
        <PendingFacts facts={[{ label: "Prácticas", value: null }]} />
      </DossierSection>
      <Separator />
      <DossierSection title="Alta en LabWin">
        <PendingFacts
          facts={[
            { label: "Protocolo", value: null },
            { label: "Sede", value: sede },
          ]}
        />
      </DossierSection>
    </>
  );
}
