import { useCallback, useEffect, useMemo, useState } from "react";
import { EllipsisIcon, InfoIcon, PencilIcon, PlusIcon, Trash2Icon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { preparationsApi, type PreparationList, type PreparationRow } from "../lib/preparations";
import { ApiError } from "../lib/types";
import { PreparationDialog } from "./PreparationDialog";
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
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const COLLATOR = new Intl.Collator("es", { sensitivity: "base", numeric: true });

type Props = { onSessionLost: () => void };

/** How to come prepared for each study, as the laboratory writes it; the closing quotes it (ADR 0108). */
export function PreparationsConfig({ onSessionLost }: Props) {
  const [data, setData] = useState<PreparationList | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [editing, setEditing] = useState<PreparationRow | "new" | null>(null);
  const [deleting, setDeleting] = useState<PreparationRow | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await preparationsApi.list(signal));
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

  const rows = useMemo(
    () => [...(data?.rows ?? [])].sort((a, b) => COLLATOR.compare(a.title, b.title)),
    [data],
  );
  const pendingCount = rows.filter((row) => row.status === "pending").length;
  const canEdit = data?.can_edit ?? false;

  const saved = (row: PreparationRow) => {
    setEditing(null);
    setData((current) =>
      current
        ? { ...current, rows: [...current.rows.filter((other) => other.id !== row.id), row] }
        : current,
    );
    setNotice(
      row.status === "sent"
        ? `Guardado: el bot manda «${row.title}» en el cierre de esas prácticas.`
        : `Guardado: «${row.title}» queda en «Falta confirmar».`,
    );
  };

  const remove = async (row: PreparationRow) => {
    setDeleting(null);
    try {
      await preparationsApi.remove(row.id);
      setNotice(`Eliminada: «${row.title}».`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        onSessionLost();
        return;
      }
      if (!(err instanceof ApiError && err.status === 404)) {
        setNotice("No se pudo eliminar. Intentá de nuevo.");
        return;
      }
    }
    void load();
  };

  return (
    <SettingsPage
      title="Preparaciones"
      description="Las indicaciones del laboratorio para venir a hacerse cada estudio. El bot las manda tal cual al final del cierre, solo para las prácticas del pedido; una pregunta sobre preparación la sigue respondiendo una persona."
      actions={
        canEdit ? (
          <Button
            type="button"
            onClick={() => {
              setNotice(null);
              setEditing("new");
            }}
          >
            <PlusIcon data-icon="inline-start" />
            Nueva preparación
          </Button>
        ) : null
      }
    >
      <div className="grid gap-2" aria-live="polite">
        {notice ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>{notice}</AlertTitle>
          </Alert>
        ) : null}
        {data && rows.length > 0 && !canEdit ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>Solo lectura</AlertTitle>
            <AlertDescription>Las preparaciones las cambia un admin del laboratorio.</AlertDescription>
          </Alert>
        ) : null}
        {data && rows.length === 0 ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>Todavía no hay preparaciones</AlertTitle>
            <AlertDescription>Mientras tanto, el cierre no dice nada sobre cómo prepararse.</AlertDescription>
          </Alert>
        ) : null}
        {pendingCount > 0 ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>
              {pendingCount === 1 ? "1 preparación" : `${pendingCount} preparaciones`} sin prácticas
            </AlertTitle>
            <AlertDescription>El bot no las manda hasta que tengan a qué prácticas corresponden.</AlertDescription>
          </Alert>
        ) : null}
      </div>

      {loadFailed ? <p className="text-sm text-destructive">No se pudieron cargar las preparaciones.</p> : null}
      {data === null && !loadFailed ? (
        <div className="grid gap-2">
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
      ) : null}

      {rows.length > 0 ? (
        <div className="rounded-lg border bg-card">
          <Table>
            <TableHeader className="bg-muted/40">
              <TableRow>
                <TableHead className="px-3.5 text-xs text-muted-foreground">Preparación</TableHead>
                <TableHead className="px-3.5 text-xs text-muted-foreground">Prácticas</TableHead>
                <TableHead className="w-36 px-3.5 text-xs text-muted-foreground">Estado</TableHead>
                {canEdit ? (
                  <TableHead className="w-12">
                    <span className="sr-only">Acciones</span>
                  </TableHead>
                ) : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <PreparationTableRow
                  key={row.id}
                  row={row}
                  canEdit={canEdit}
                  onEdit={() => {
                    setNotice(null);
                    setEditing(row);
                  }}
                  onDelete={() => setDeleting(row)}
                />
              ))}
            </TableBody>
          </Table>
        </div>
      ) : null}

      <PreparationDialog
        row={editing}
        onClose={() => setEditing(null)}
        onSaved={saved}
        onGone={() => {
          setEditing(null);
          setNotice("Esa preparación ya no está: la eliminó otra persona.");
          void load();
        }}
        onSessionLost={onSessionLost}
      />

      <AlertDialog open={deleting !== null} onOpenChange={(next) => !next && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Eliminar «{deleting?.title}»?</AlertDialogTitle>
            <AlertDialogDescription>El cierre deja de mandar estas indicaciones.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => deleting && void remove(deleting)}>
              Eliminar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsPage>
  );
}

type RowProps = { row: PreparationRow; canEdit: boolean; onEdit: () => void; onDelete: () => void };

function PreparationTableRow({ row, canEdit, onEdit, onDelete }: RowProps) {
  return (
    <TableRow className="align-top">
      <TableCell className="px-3.5 whitespace-normal">
        <p className="font-medium">{row.title}</p>
        <p className="line-clamp-3 text-sm whitespace-pre-line text-muted-foreground">{row.body}</p>
      </TableCell>
      <TableCell className="px-3.5 whitespace-normal">
        {row.practices.length ? (
          <ul className="grid gap-0.5">
            {row.practices.map((practice) => (
              <li key={practice.abrev} className="text-sm">
                <span className="font-mono text-xs text-muted-foreground">{practice.abrev}</span>{" "}
                {practice.nombre || <span className="text-muted-foreground">(no está en Prácticas)</span>}
              </li>
            ))}
          </ul>
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </TableCell>
      <TableCell className="px-3.5">
        {row.status === "sent" ? <Badge variant="ok">El bot la manda</Badge> : <Badge variant="human">Falta confirmar</Badge>}
      </TableCell>
      {canEdit ? (
        <TableCell className="py-1">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button type="button" variant="ghost" size="icon-sm" aria-label={`Acciones para ${row.title}`}>
                <EllipsisIcon />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-44">
              <DropdownMenuItem onSelect={onEdit}>
                <PencilIcon />
                Editar
              </DropdownMenuItem>
              <DropdownMenuItem variant="destructive" onSelect={onDelete}>
                <Trash2Icon />
                Eliminar
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </TableCell>
      ) : null}
    </TableRow>
  );
}
