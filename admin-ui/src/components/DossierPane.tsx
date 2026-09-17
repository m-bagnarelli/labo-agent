import type { ConversationDetailOut } from "../lib/types";
import { DossierExtraction } from "./DossierExtraction";
import { DossierGates } from "./DossierGates";
import { DossierHeader, LabwinError } from "./DossierHeader";
import { DossierOrder } from "./DossierOrder";

type Props = {
  detail: ConversationDetailOut | null;
};

export function DossierPane({ detail }: Props) {
  if (!detail) {
    return (
      <aside className="flex h-full items-center justify-center border-l border-[var(--line)] bg-[var(--bg)] text-sm text-[var(--text-muted)]">
        El expediente aparece cuando abrís un hilo.
      </aside>
    );
  }

  const extraction = detail.order?.extraction ?? null;
  const validated = detail.order?.validated_data ?? null;

  return (
    <aside className="flex h-full min-h-0 flex-col overflow-y-auto border-l border-[var(--line)] bg-[var(--bg)]">
      <DossierHeader detail={detail} />
      {detail.labwin_error ? <LabwinError message={detail.labwin_error} /> : null}
      <DossierOrder order={detail.order} />
      {extraction ? <DossierExtraction extraction={extraction} /> : null}
      {validated ? <DossierGates data={validated} /> : null}
    </aside>
  );
}
