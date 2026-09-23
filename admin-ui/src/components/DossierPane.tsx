import { FolderOpenIcon } from "lucide-react";

import type { ConversationDetailOut, SedeOut } from "../lib/types";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Separator } from "@/components/ui/separator";
import { DossierExtraction } from "./DossierExtraction";
import { DossierFindings } from "./DossierFindings";
import { CaseResolution, DossierHeader, LabwinError } from "./DossierHeader";
import { DossierLlmDebug } from "./DossierLlmDebug";
import { DossierOrder } from "./DossierOrder";
import { DossierRequest } from "./DossierRequest";

// A close shown on a case that is handed off again would read as current.
const HANDED_OFF = new Set(["DERIVADO_HUMANO", "CONTROLADO_POR_HUMANO"]);

type Props = {
  detail: ConversationDetailOut | null;
  sedes: SedeOut[];
};

export function DossierPane({ detail, sedes }: Props) {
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
      {resolution ? <CaseResolution resolution={resolution} /> : null}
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
