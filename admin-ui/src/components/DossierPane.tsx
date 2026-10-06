import { CircleCheckIcon, FolderOpenIcon } from "lucide-react";

import type { AdminClient, ConversationDetailOut, PracticeChoice, SedeOut } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Separator } from "@/components/ui/separator";
import { DossierExtraction } from "./DossierExtraction";
import { DossierFindings } from "./DossierFindings";
import { CaseResolution, DossierHeader, LabwinError } from "./DossierHeader";
import { DossierLlmDebug } from "./DossierLlmDebug";
import { DossierOrder } from "./DossierOrder";
import { DossierPractices } from "./DossierPractices";
import { DossierRequest } from "./DossierRequest";

// A close shown on a case that is handed off again would read as current.
const HANDED_OFF = new Set(["DERIVADO_HUMANO", "CONTROLADO_POR_HUMANO"]);

type Props = {
  detail: ConversationDetailOut | null;
  sedes: SedeOut[];
  client: AdminClient;
  busy: boolean;
  /** After the operator resolved practices: whether the bot already resumed. */
  notice: string | null;
  onResolvePractices: (choices: PracticeChoice[], removed: string[], remember: string[]) => Promise<boolean>;
};

export function DossierPane({ detail, sedes, client, busy, notice, onResolvePractices }: Props) {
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

  const { extraction, resolution, findings, leadFindings } = dossierParts(detail);

  return (
    <aside className="flex h-full min-h-0 flex-col overflow-y-auto border-l bg-background">
      <DossierHeader
        detail={detail}
        actions={<DossierLlmDebug key={detail.id} turns={detail.llm_turns ?? []} />}
      />
      {detail.labwin_error ? <LabwinError message={detail.labwin_error} /> : null}
      {notice ? (
        <div className="px-4 pb-4" aria-live="polite">
          <Alert>
            <CircleCheckIcon />
            <AlertTitle>Prácticas resueltas</AlertTitle>
            <AlertDescription>{notice}</AlertDescription>
          </Alert>
        </div>
      ) : null}
      {resolution ? <CaseResolution resolution={resolution} /> : null}
      {detail.practices_to_resolve?.length ? (
        <>
          <DossierPractices
            key={detail.id}
            conversationId={detail.id}
            practices={detail.practices_to_resolve}
            client={client}
            busy={busy}
            onSubmit={onResolvePractices}
          />
          <Separator />
        </>
      ) : null}
      {leadFindings ? (
        <DossierFindings findings={findings} className={detail.labwin_error ? "pt-4" : undefined} />
      ) : null}
      <Separator />
      <DossierRequest request={detail.request ?? null} sedes={sedes} sedeName={detail.sede_name} />
      <Separator />
      <DossierOrder
        order={detail.order}
        writeStatus={detail.labwin_write_status}
        request={detail.request ?? null}
      />
      {extraction ? (
        <>
          <Separator />
          <DossierExtraction extraction={extraction} findings={leadFindings ? null : findings} />
        </>
      ) : null}
    </aside>
  );
}

function dossierParts(detail: ConversationDetailOut) {
  const resolution = detail.resolution && !HANDED_OFF.has(detail.state) ? detail.resolution : null;
  return {
    extraction: detail.order?.extraction ?? null,
    resolution,
    findings: detail.order?.validated_data?.report,
    // On a confirmed or finalized case the gate report is history, not a blocker.
    leadFindings: detail.state !== "DONE" && !resolution,
  };
}
