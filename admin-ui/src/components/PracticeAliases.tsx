import { useCallback, useEffect, useState, type FormEvent } from "react";
import { BookmarkIcon, EllipsisIcon, PlusIcon, Trash2Icon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { aliasesApi, type AliasList, type PracticeAlias } from "../lib/practices";
import { announceConfigChange } from "../lib/settings";
import { ApiError, type NomenRow } from "../lib/types";
import { NomenPicker } from "./NomenPicker";
import { SettingsPage } from "./SettingsLayout";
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
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldGroup, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Props = { onSessionLost: () => void };

/**
 * Studies remembered for good: chosen in the dossier («Recordar para próximas órdenes», ADR 0073) or added here by an
 * admin, each with one LabWin practice or several («UROCULTIVO» → RDC + TIP + ATB, ADR 0079).
 */
export function PracticeAliases({ onSessionLost }: Props) {
  const [data, setData] = useState<AliasList | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [deleting, setDeleting] = useState<PracticeAlias | null>(null);
  const [deleteFailed, setDeleteFailed] = useState(false);
  const [adding, setAdding] = useState(false);
  const [written, setWritten] = useState("");
  const [picked, setPicked] = useState<NomenRow[]>([]);
  const [saving, setSaving] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await aliasesApi.list(signal));
        setLoadFailed(false);
      } catch (err) {
        if (isAbortError(err)) return;
        if (err instanceof ApiError && err.status === 403) {
          onSessionLost();
          return;
        }
        setLoadFailed(true);
      }
    },
    [onSessionLost],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const confirmDelete = async () => {
    const alias = deleting;
    setDeleting(null);
    if (!alias) return;
    try {
      await aliasesApi.remove(alias.id);
      setDeleteFailed(false);
      announceConfigChange();
    } catch {
      setDeleteFailed(true);
    }
    await load();
  };

  const openAdd = () => {
    setWritten("");
    setPicked([]);
    setAddError(null);
    setAdding(true);
  };

  const add = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!written.trim() || picked.length === 0) return;
    setSaving(true);
    setAddError(null);
    try {
      await aliasesApi.add(
        written.trim(),
        picked.map((row) => row.abbreviation),
      );
      setAdding(false);
      announceConfigChange();
      await load();
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) onSessionLost();
      else setAddError("No se pudo guardar. Revisá las prácticas e intentá de nuevo.");
    } finally {
      setSaving(false);
    }
  };

  const canEdit = Boolean(data?.can_edit);

  return (
    <SettingsPage
      title="Nombres recordados"
      description="Cuando una orden o un paciente escribe uno de estos nombres, el bot usa esas prácticas sin preguntar. Se suman desde el expediente con «Recordar para próximas órdenes» o desde acá."
      actions={
        canEdit ? (
          <Button type="button" size="sm" onClick={openAdd}>
            <PlusIcon data-icon="inline-start" />
            Recordar estudio
          </Button>
        ) : null
      }
    >
      {loadFailed ? <p className="text-sm text-destructive">No se pudieron cargar los nombres recordados.</p> : null}
      {deleteFailed ? (
        <p role="alert" className="text-sm text-destructive">
          No se pudo olvidar. Intentá de nuevo.
        </p>
      ) : null}
      {data === null && !loadFailed ? (
        <div className="grid gap-2">
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
      ) : null}

      {data && data.rows.length === 0 ? (
        <Empty className="rounded-lg border bg-card">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <BookmarkIcon />
            </EmptyMedia>
            <EmptyTitle>Todavía no hay nombres recordados</EmptyTitle>
            <EmptyDescription>
              Cuando un estudio no coincide con una sola práctica, el bot lo deriva para que una persona elija.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      ) : null}

      {data && data.rows.length > 0 ? (
        <div className="rounded-lg border bg-card">
          <Table>
            <TableHeader className="bg-muted/40">
              <TableRow>
                <TableHead className="px-3.5 text-xs text-muted-foreground">Como lo escriben</TableHead>
                <TableHead className="px-3.5 text-xs text-muted-foreground">Prácticas de LabWin</TableHead>
                <TableHead className="w-36 px-3.5 text-xs text-muted-foreground">Quién</TableHead>
                {canEdit ? (
                  <TableHead className="w-12">
                    <span className="sr-only">Acciones</span>
                  </TableHead>
                ) : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.rows.map((alias) => (
                <TableRow key={alias.id}>
                  <TableCell className="px-3.5 align-top font-medium whitespace-normal">{alias.written}</TableCell>
                  <TableCell className="px-3.5 align-top whitespace-normal">
                    <ul className="flex flex-wrap gap-1.5">
                      {alias.practices.map((practice) => (
                        <li
                          key={practice.abrev}
                          className="inline-flex min-h-6 items-center gap-2 rounded-md border bg-muted/40 px-2 py-0.5 text-xs"
                        >
                          {practice.nombre}
                          <span className="font-mono text-muted-foreground">{practice.abrev}</span>
                        </li>
                      ))}
                    </ul>
                  </TableCell>
                  <TableCell className="px-3.5 align-top text-muted-foreground">{alias.operator ?? "—"}</TableCell>
                  {canEdit ? (
                    <TableCell className="py-1 align-top">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Acciones para «${alias.written}»`}
                          >
                            <EllipsisIcon />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-44">
                          <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(alias)}>
                            <Trash2Icon />
                            Olvidar
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : null}

      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent className="sm:max-w-lg">
          <form onSubmit={(event) => void add(event)} className="grid gap-5">
            <DialogHeader>
              <DialogTitle>Recordar estudio</DialogTitle>
              <DialogDescription>
                Un estudio puede ser varias prácticas: «Urocultivo» es recuento de colonias, tipificación y
                antibiograma.
              </DialogDescription>
            </DialogHeader>
            <FieldGroup className="gap-4">
              <Field>
                <FieldLabel htmlFor="alias-written">Como lo escribe el médico</FieldLabel>
                <Input
                  id="alias-written"
                  value={written}
                  onChange={(event) => setWritten(event.target.value)}
                  placeholder="Por ejemplo «Urocultivo»"
                  autoComplete="off"
                  maxLength={255}
                  required
                />
              </Field>
              <FieldSet>
                <FieldLegend variant="label">Prácticas de LabWin</FieldLegend>
                <NomenPicker
                  idPrefix="alias-practice"
                  search={(q) => aliasesApi.searchNomen(q)}
                  selected={picked}
                  onChange={setPicked}
                />
              </FieldSet>
            </FieldGroup>
            {addError ? (
              <p role="alert" className="text-sm text-destructive">
                {addError}
              </p>
            ) : null}
            <DialogFooter>
              <DialogClose asChild>
                <Button type="button" variant="outline" disabled={saving}>
                  Cancelar
                </Button>
              </DialogClose>
              <Button type="submit" disabled={saving || !written.trim() || picked.length === 0}>
                Recordar
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Olvidar «{deleting?.written}»?</AlertDialogTitle>
            <AlertDialogDescription>
              La próxima vez que aparezca, si no coincide con una sola práctica, el bot vuelve a derivarlo para que una
              persona elija.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void confirmDelete()}>
              Olvidar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsPage>
  );
}
