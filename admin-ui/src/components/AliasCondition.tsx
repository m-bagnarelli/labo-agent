import type { PracticeRef } from "../lib/practices";
import { cn } from "@/lib/utils";

/** «Solo si la orden también pide COL, HDR o LDL»: a synonym that depends on the rest of the order (ADR 0091). */
export function AliasCondition({ requires, className }: { requires: PracticeRef[] | null; className?: string }) {
  if (!requires || requires.length === 0) return null;
  return (
    <span className={cn("text-xs text-muted-foreground", className)}>
      Solo si la orden también pide{" "}
      {requires.map((p, i) => (
        <span key={p.abrev}>
          {i > 0 ? (i === requires.length - 1 ? " o " : ", ") : null}
          <abbr title={p.nombre || undefined} className="font-mono no-underline">
            {p.abrev}
          </abbr>
        </span>
      ))}
    </span>
  );
}
