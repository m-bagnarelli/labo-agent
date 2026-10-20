import type { ReactNode } from "react";

/** One topic of the dossier (ADR 0080): a heading and its facts. */
export function DossierSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="px-4 py-4">
      <h3 className="text-[11px] font-medium tracking-wider text-muted-foreground uppercase">{title}</h3>
      {children}
    </section>
  );
}

export type Fact = { label: string; value: ReactNode };

/** A fact the open request still needs: shown instead of left out. */
export const MISSING = <span className="text-muted-foreground">Falta</span>;

/** Label → value rows; a fact with no value is left out. */
export function Facts({ facts, empty }: { facts: Fact[]; empty: string }) {
  const shown = facts.filter((fact) => fact.value !== null && fact.value !== undefined && fact.value !== "");
  if (shown.length === 0) {
    return <p className="mt-2 text-sm text-pretty text-muted-foreground">{empty}</p>;
  }
  return (
    <dl className="mt-3 flex flex-col gap-2">
      {shown.map((fact) => (
        <div key={fact.label} className="grid grid-cols-[104px_1fr] gap-3 text-sm">
          <dt className="text-muted-foreground">{fact.label}</dt>
          <dd className="min-w-0 break-words">{fact.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Labels with their place kept: what a section will hold once the patient sends the request. */
export function PendingFacts({ facts }: { facts: Fact[] }) {
  return (
    <dl className="mt-3 flex flex-col gap-2">
      {facts.map((fact) => (
        <div key={fact.label} className="grid grid-cols-[104px_1fr] gap-3 text-sm">
          <dt className="text-muted-foreground">{fact.label}</dt>
          <dd className="min-w-0 break-words">
            {fact.value ?? (
              <>
                <span aria-hidden className="text-muted-foreground/60">
                  —
                </span>
                <span className="sr-only">Pendiente</span>
              </>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}
