import { CircleCheckIcon, FolderOpenIcon } from "lucide-react";

import type { AdminClient, ConversationDetailOut, PracticeChoice } from "../lib/types";
import { formatClock, formatShortDay } from "../lib/time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Separator } from "@/components/ui/separator";
import { DossierAlta } from "./DossierAlta";
import { DossierBooking } from "./DossierBooking";
import { DossierCoverage } from "./DossierCoverage";
import { DossierSection, Facts } from "./DossierFacts";
import { DossierInquiries } from "./DossierInquiries";
import { DossierFindings } from "./DossierFindings";
import { CaseResolution, DossierHeader, LabwinError } from "./DossierHeader";
import { DossierPatient } from "./DossierPatient";
import { DossierPractices } from "./DossierPractices";
import { DossierStudies } from "./DossierStudies";

// A close shown on a case that is handed off again would read as current.
// PREINGRESO waits for reception, like the other human cases (ADR 0100).
const HANDED_OFF = new Set(["DERIVADO_HUMANO", "CONTROLADO_POR_HUMANO", "PREINGRESO"]);

type Props = {
  detail: ConversationDetailOut | null;
  client: AdminClient;
  busy: boolean;
  /** After the operator resolved practices: whether the bot already resumed. */
  notice: string | null;
  /** The thread's messages so far, for a conversation with no request. */
  messageCount: number;
  /** The laboratory has one sede: the dossier does not name it. */
  singleSede: boolean;
  onResolvePractices: (choices: PracticeChoice[], removed: string[], remember: string[]) => Promise<boolean>;
};

export function DossierPane({ detail, client, busy, notice, messageCount, singleSede, onResolvePractices }: Props) {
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
  const inquiries = detail.inquiries ?? [];
  // Only a live booking: a cancelled one must not read as the patient's visit.
  const booking = detail.booking?.status === "booked" ? detail.booking : null;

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
      {booking ? (
        <>
          <DossierBooking booking={booking} />
          <Separator />
        </>
      ) : null}
      {dossier?.kind ? (
        <DossierCase dossier={dossier} inquiries={inquiries} singleSede={singleSede} />
      ) : (
        <DossierGeneral
          createdAt={detail.created_at}
          messageCount={messageCount}
          inquiries={inquiries}
          closed={resolution !== null || detail.state === "DONE"}
        />
      )}
    </aside>
  );
}

type GeneralProps = {
  createdAt: string;
  messageCount: number;
  inquiries: NonNullable<ConversationDetailOut["inquiries"]>;
  /** Finalized by an operator or done: the line says it ended without a request. */
  closed: boolean;
};

/** No request: most conversations are a question (hours, an insurer, whether we do a study) and never reach
 * LabWin. The dossier says what is known about the conversation and what was asked. */
function DossierGeneral({ createdAt, messageCount, inquiries, closed }: GeneralProps) {
  return (
    <>
      <DossierSection title="Conversación">
        <Facts
          empty=""
          facts={[
            { label: "Inicio", value: <span className="whitespace-nowrap">{`${formatShortDay(createdAt)} · ${formatClock(createdAt)}`}</span> },
            { label: "Mensajes", value: messageCount > 0 ? <span className="tabular">{messageCount}</span> : null },
          ]}
        />
        {closed ? <p className="mt-3 text-sm text-pretty text-muted-foreground">Terminó sin pedido de estudios.</p> : null}
      </DossierSection>
      {inquiries.length > 0 ? (
        <>
          <Separator />
          <DossierInquiries inquiries={inquiries} />
        </>
      ) : null}
    </>
  );
}

/** A request: the case by topic (ADR 0080), and what else the patient asked. */
function DossierCase({
  dossier,
  inquiries,
  singleSede,
}: {
  dossier: NonNullable<ConversationDetailOut["dossier"]>;
  inquiries: NonNullable<ConversationDetailOut["inquiries"]>;
  singleSede: boolean;
}) {
  const walkIn = dossier.kind === "estudio_sin_orden";
  return (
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
        singleSede={singleSede}
      />
      {inquiries.length > 0 ? (
        <>
          <Separator />
          <DossierInquiries inquiries={inquiries} />
        </>
      ) : null}
    </>
  );
}
