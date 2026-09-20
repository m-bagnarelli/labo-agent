import type { ConversationDetailOut, SedeOut } from "../lib/types";
import { DossierExtraction } from "./DossierExtraction";
import { DossierGates } from "./DossierGates";
import { DossierHeader, LabwinError } from "./DossierHeader";
import { DossierLlmDebug } from "./DossierLlmDebug";
import { DossierOrder } from "./DossierOrder";
import { DossierRequest } from "./DossierRequest";

type Props = {
  detail: ConversationDetailOut | null;
  sedes: SedeOut[];
};

export function DossierPane({ detail, sedes }: Props) {
  if (!detail) {
    return (
      <aside className="flex h-full items-center justify-center border-l border-(--line) bg-(--bg) text-sm text-(--text-muted)">
        El expediente aparece cuando abrís un hilo.
      </aside>
    );
  }

  const extraction = detail.order?.extraction ?? null;
  const validated = detail.order?.validated_data ?? null;

  return (
    <aside className="flex h-full min-h-0 flex-col overflow-y-auto border-l border-(--line) bg-(--bg)">
      <DossierHeader detail={detail} />
      {detail.labwin_error ? <LabwinError message={detail.labwin_error} /> : null}
      <DossierLlmDebug key={detail.id} turns={detail.llm_turns ?? []} />
      <DossierRequest
        request={detail.request ?? null}
        sedes={sedes}
        sedeName={detail.sede_name}
      />
      <DossierOrder order={detail.order} />
      {extraction ? <DossierExtraction extraction={extraction} /> : null}
      {validated ? <DossierGates data={validated} /> : null}
    </aside>
  );
}
