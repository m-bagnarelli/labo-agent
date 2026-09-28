import { useEffect, useState, type FormEvent } from "react";
import { HistoryIcon } from "lucide-react";

import { coverageApi, findingText, SOURCE_LABELS, type Revision, type WriteResult } from "../lib/coverage";
import { isAbortError } from "../lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Item, ItemActions, ItemContent, ItemDescription, ItemGroup, ItemTitle } from "@/components/ui/item";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";

const WHEN = new Intl.DateTimeFormat("es-AR", { dateStyle: "short", timeStyle: "short" });

type Props = {
  /** Current revision; restoring needs it. Bumping it reloads the list. */
  revision: number | null;
  canEdit: boolean;
  /** Why the last restore failed, shown in the sheet. */
  error: string | null;
  /** Runs the restore; resolves null when it failed (the caller shows why). */
  onRestore: (id: number, confirmRemovals: number | null, dryRun: boolean) => Promise<WriteResult | null>;
};

/** Every change to the list, who made it and when; an admin can restore any version. */
export function CoverageHistory({ revision, canEdit, error, onRestore }: Props) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Revision[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [pending, setPending] = useState<{ id: number; preview: WriteResult } | null>(null);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setFailed(false);
    coverageApi
      .revisions(controller.signal)
      .then(setRows)
      .catch((err) => {
        if (!isAbortError(err)) setFailed(true);
      });
    return () => controller.abort();
  }, [open, revision]);

  const askRestore = async (id: number) => {
    const preview = await onRestore(id, null, true);
    if (preview) setPending({ id, preview });
  };

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button type="button" variant="outline" size="sm">
          <HistoryIcon data-icon="inline-start" />
          Historial
        </Button>
      </SheetTrigger>
      <SheetContent className="w-full gap-0 data-[side=right]:sm:max-w-lg">
        <SheetHeader className="border-b">
          <SheetTitle>Historial de cambios</SheetTitle>
          <SheetDescription>Cada guardado queda acá. Restaurar una versión crea un cambio nuevo.</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto p-2">
          {error ? (
            <p className="p-2 text-sm text-destructive" aria-live="polite">
              {error}
            </p>
          ) : null}
          {failed ? <p className="p-2 text-sm text-destructive">No se pudo cargar el historial.</p> : null}
          {rows === null && !failed ? (
            <div className="grid gap-2 p-2">
              <Skeleton className="h-12" />
              <Skeleton className="h-12" />
            </div>
          ) : null}
          <ItemGroup className="gap-1">
            {rows?.map((row) => (
              <Item key={row.id} size="sm" className="items-start">
                <ItemContent>
                  <ItemTitle>
                    {SOURCE_LABELS[row.source]}
                    {row.id === revision ? <Badge variant="ok">Actual</Badge> : null}
                  </ItemTitle>
                  <ItemDescription>
                    <time dateTime={row.created_at}>{WHEN.format(new Date(row.created_at))}</time>
                    {" · "}
                    {row.operator ?? "script"}
                  </ItemDescription>
                  <ChangeSummary row={row} />
                </ItemContent>
                {canEdit && row.id !== revision ? (
                  <ItemActions>
                    <Button type="button" variant="ghost" size="sm" onClick={() => void askRestore(row.id)}>
                      Restaurar
                    </Button>
                  </ItemActions>
                ) : null}
              </Item>
            ))}
          </ItemGroup>
        </div>
        {pending ? (
          <RestoreDialog
            preview={pending.preview}
            onCancel={() => setPending(null)}
            onConfirm={async (confirm) => {
              const saved = await onRestore(pending.id, confirm, false);
              if (saved) setPending(null);
            }}
          />
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

function ChangeSummary({ row }: { row: Revision }) {
  const groups: [string, string[]][] = [
    ["Agregadas", row.added],
    ["Cambiadas", row.changed],
    ["Eliminadas", row.removed],
  ];
  const visible = groups.filter(([, names]) => names.length > 0);
  if (visible.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">{row.reordered ? "Cambió el orden." : "Sin cambios."}</p>
    );
  }
  const counts = visible.map(([label, names]) => `${label.toLowerCase()}: ${names.length}`);
  if (row.reordered) counts.push("orden cambiado");
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-muted-foreground">{counts.join(" · ")}</summary>
      <dl className="mt-1 grid gap-1">
        {visible.map(([label, names]) => (
          <div key={label}>
            <dt className="font-medium">{label}</dt>
            <dd className="text-muted-foreground">{names.join(", ")}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

type RestoreProps = {
  preview: WriteResult;
  onCancel: () => void;
  onConfirm: (confirmRemovals: number | null) => Promise<void>;
};

function RestoreDialog({ preview, onCancel, onConfirm }: RestoreProps) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const required = preview.confirm_removals_required;
  const ready = required === null || typed.trim() === String(required);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    try {
      await onConfirm(required);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(next) => (next ? undefined : onCancel())}>
      <DialogContent>
        <form onSubmit={(event) => void submit(event)} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>¿Restaurar esta versión?</DialogTitle>
            <DialogDescription>
              {preview.added.length} se agregan, {preview.changed.length} cambian y {preview.removed.length} se
              eliminan. Las eliminadas pasan a ser «no trabajamos con esa obra social».
            </DialogDescription>
          </DialogHeader>
          {preview.findings.length > 0 ? (
            <ul className="list-disc pl-5 text-sm text-muted-foreground">
              {preview.findings.slice(0, 8).map((finding) => (
                <li key={`${finding.code}-${finding.name}-${finding.message}`}>{findingText(finding)}</li>
              ))}
            </ul>
          ) : null}
          {required !== null ? (
            <Field>
              <FieldLabel htmlFor="restore-confirm">Escribí {required} para confirmar</FieldLabel>
              <Input
                id="restore-confirm"
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                inputMode="numeric"
                autoComplete="off"
                required
              />
              <FieldDescription>Son muchas obras sociales eliminadas de una vez.</FieldDescription>
            </Field>
          ) : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancelar
              </Button>
            </DialogClose>
            <Button type="submit" disabled={!ready || busy}>
              Restaurar
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
