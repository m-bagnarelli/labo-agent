import { useState } from "react";
import { BookmarkIcon, PencilIcon, PlusIcon, Trash2Icon } from "lucide-react";

import type { Practice, PracticeAlias, PracticeRef } from "../lib/practices";
import { pesos, pricesHref, type PriceRow } from "../lib/prices";
import { AliasCondition } from "./AliasCondition";
import { WeekdayLetters } from "./WeekdayLetters";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";

const COLLATOR = new Intl.Collator("es", { sensitivity: "base" });

function turnaroundText(days: number): string | null {
  return days ? `${days} ${days === 1 ? "día hábil" : "días hábiles"}` : null;
}

type Props = {
  /** The practice shown; null closes the sheet. */
  practice: Practice | null;
  /** The synonyms that load this practice, alone or with others. */
  aliases: PracticeAlias[];
  canEditPractice: boolean;
  canEditAliases: boolean;
  /** Until the synonyms are «ready», the list says so instead of «none». */
  aliasesStatus: "loading" | "failed" | "ready";
  /** The price list's rows that include this practice; null until the list loads (or when it fails). */
  prices: PriceRow[] | null;
  onClose: () => void;
  onEdit: (practice: Practice) => void;
  onAddAlias: (practice: Practice) => void;
  onRemoveAlias: (alias: PracticeAlias) => Promise<void>;
};

/** One practice and every synonym that leads to it: how the lab sees «what does the bot call TSH». */
export function PracticeDetail({
  practice,
  aliases,
  canEditPractice,
  canEditAliases,
  aliasesStatus,
  prices,
  onClose,
  onEdit,
  onAddAlias,
  onRemoveAlias,
}: Props) {
  const [removing, setRemoving] = useState<PracticeAlias | null>(null);
  const sorted = [...aliases].sort((a, b) => COLLATOR.compare(a.written, b.written));
  const others = (alias: PracticeAlias) => alias.practices.filter((p) => p.abrev !== practice?.abrev);
  const removingOthers = removing ? others(removing) : [];

  return (
    <Sheet
      open={practice !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <SheetContent className="w-full gap-0 data-[side=right]:sm:max-w-lg">
        {practice ? (
          <>
            <SheetHeader className="border-b pr-12">
              <SheetTitle className="text-pretty">{practice.nombre}</SheetTitle>
              <SheetDescription className="font-mono">{practice.abrev}</SheetDescription>
            </SheetHeader>
            <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto px-4 py-4">
              <section aria-label="Datos de la práctica" className="grid gap-3">
                <dl className="grid gap-2 text-sm">
                  <div className="grid grid-cols-[120px_1fr] items-center gap-3">
                    <dt className="text-muted-foreground">Se hace</dt>
                    <dd>
                      {practice.not_done ? (
                        "No la hace el laboratorio"
                      ) : (
                        <WeekdayLetters days={practice.realization_days} />
                      )}
                    </dd>
                  </div>
                  <div className="grid grid-cols-[120px_1fr] items-center gap-3">
                    <dt className="text-muted-foreground">Resultado</dt>
                    <dd>{turnaroundText(practice.turnaround_days) ?? <span className="text-muted-foreground">—</span>}</dd>
                  </div>
                  {prices ? (
                    <div className="grid grid-cols-[120px_1fr] items-baseline gap-3">
                      <dt className="text-muted-foreground">Precio particular</dt>
                      <dd>
                        <PracticePrices abrev={practice.abrev} prices={prices} />
                      </dd>
                    </div>
                  ) : null}
                </dl>
                {canEditPractice ? (
                  <Button type="button" variant="outline" size="sm" className="w-fit" onClick={() => onEdit(practice)}>
                    <PencilIcon data-icon="inline-start" />
                    Editar práctica
                  </Button>
                ) : null}
              </section>

              <section aria-labelledby="practice-aliases-title" className="grid gap-3">
                <div className="flex items-center justify-between gap-3">
                  <h3
                    id="practice-aliases-title"
                    className="text-[11px] font-medium tracking-wider text-muted-foreground uppercase"
                  >
                    Sinónimos{aliasesStatus === "ready" ? <span className="tabular font-mono"> ({sorted.length})</span> : null}
                  </h3>
                  {canEditAliases ? (
                    <Button type="button" variant="outline" size="sm" onClick={() => onAddAlias(practice)}>
                      <PlusIcon data-icon="inline-start" />
                      Agregar sinónimo
                    </Button>
                  ) : null}
                </div>
                <AliasRows
                  aliases={sorted}
                  status={aliasesStatus}
                  others={others}
                  canEdit={canEditAliases}
                  onRemove={setRemoving}
                />
              </section>
            </div>
          </>
        ) : null}
      </SheetContent>

      <RemoveAliasDialog
        alias={removing}
        others={removingOthers}
        onCancel={() => setRemoving(null)}
        onConfirm={(alias) => {
          setRemoving(null);
          void onRemoveAlias(alias);
        }}
      />
    </Sheet>
  );
}

/**
 * What the bot quotes for this practice alone, and the list's studies that charge it together with others: RDC
 * alone has no price even though UROCULTIVO (RDC + TIP + ATB) does (ADR 0096).
 */
function PracticePrices({ abrev, prices }: { abrev: string; prices: PriceRow[] }) {
  const own = prices.find((row) => row.practices.length === 1);
  const partOf = prices.filter((row) => row.practices.length > 1);
  if (!own && partOf.length === 0) return <span className="text-muted-foreground">—</span>;
  return (
    <div className="grid gap-0.5">
      {own ? (
        <span>
          <span className="tabular font-mono">{pesos(own.amount)}</span>
          <span className="text-muted-foreground"> · {own.written.trim()}</span>
        </span>
      ) : null}
      {partOf.map((row) => (
        <span key={row.key} className="text-muted-foreground">
          Parte de {row.written.trim()} (<span className="tabular font-mono">{pesos(row.amount)}</span>)
        </span>
      ))}
      <a href={pricesHref(abrev)} className="w-fit text-xs underline underline-offset-4">
        Ver en Precios particulares
      </a>
    </div>
  );
}

type RowsProps = {
  aliases: PracticeAlias[];
  status: "loading" | "failed" | "ready";
  others: (alias: PracticeAlias) => PracticeRef[];
  canEdit: boolean;
  onRemove: (alias: PracticeAlias) => void;
};

/** The practice's synonyms, each with the other practices it loads. */
function AliasRows({ aliases, status, others, canEdit, onRemove }: RowsProps) {
  if (status === "failed") return <p className="text-sm text-destructive">No se pudieron cargar los sinónimos.</p>;
  if (status === "loading") return <p className="text-sm text-muted-foreground">Cargando sinónimos…</p>;
  if (aliases.length === 0) {
    return (
      <Empty className="rounded-lg border p-6">
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <BookmarkIcon />
          </EmptyMedia>
          <EmptyTitle>Sin sinónimos</EmptyTitle>
          <EmptyDescription>
            Si una orden la escribe de otra forma y no coincide con una sola práctica, el bot la deriva para que una
            persona elija.
          </EmptyDescription>
        </EmptyHeader>
      </Empty>
    );
  }
  return (
    <ul className="divide-y rounded-lg border bg-card">
      {aliases.map((alias) => (
        <li key={alias.id} className="flex items-center gap-3 px-3 py-2">
          <div className="grid min-w-0 flex-1 gap-0.5">
            <span className="text-sm font-medium break-words">{alias.written}</span>
            <AlongWith practices={others(alias)} />
            <AliasCondition requires={alias.requires_any} />
          </div>
          {canEdit ? (
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={`Quitar «${alias.written}»`}
              onClick={() => onRemove(alias)}
            >
              <Trash2Icon />
            </Button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** «Junto con T4L, T3»: a synonym of several practices loads them all. */
function AlongWith({ practices }: { practices: PracticeRef[] }) {
  if (practices.length === 0) return null;
  return (
    <span className="text-xs text-muted-foreground">
      Junto con{" "}
      {practices.map((p, i) => (
        <span key={p.abrev}>
          {i > 0 ? ", " : null}
          <abbr title={p.nombre} className="font-mono no-underline">
            {p.abrev}
          </abbr>
        </span>
      ))}
    </span>
  );
}

type RemoveProps = {
  alias: PracticeAlias | null;
  /** The alias's other practices: removing it stops it for them too (it is one row). */
  others: PracticeRef[];
  onCancel: () => void;
  onConfirm: (alias: PracticeAlias) => void;
};

function RemoveAliasDialog({ alias, others, onCancel, onConfirm }: RemoveProps) {
  return (
    <AlertDialog
      open={alias !== null}
      onOpenChange={(open) => {
        if (!open) onCancel();
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>¿Quitar «{alias?.written}»?</AlertDialogTitle>
          <AlertDialogDescription>
            {others.length > 0
              ? `El sinónimo también carga ${others.map((p) => p.abrev).join(", ")}: deja de valer para todas. `
              : ""}
            Se quita para todos los laboratorios. La próxima vez que aparezca, si no coincide con una sola práctica, el
            bot vuelve a derivarlo para que una persona elija.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancelar</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={() => alias && onConfirm(alias)}>
            Quitar
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
