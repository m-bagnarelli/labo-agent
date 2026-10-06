import { useCallback, useEffect, useState } from "react";
import { Trash2Icon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { aliasesApi, type AliasList, type PracticeAlias } from "../lib/practices";
import { ApiError } from "../lib/types";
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
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Props = { onSessionLost: () => void };

/** Names an operator resolved for good from the dossier («usar siempre esta», ADR 0072). */
export function PracticeAliases({ onSessionLost }: Props) {
  const [data, setData] = useState<AliasList | null>(null);
  const [deleting, setDeleting] = useState<PracticeAlias | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await aliasesApi.list(signal));
      } catch (err) {
        if (isAbortError(err)) return;
        if (err instanceof ApiError && err.status === 403) onSessionLost();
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
      setFailed(false);
    } catch {
      setFailed(true);
    }
    await load();
  };

  if (!data || data.rows.length === 0) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Nombres recordados</CardTitle>
        <CardDescription>
          Elegidos en el expediente con «Usar siempre esta»: cuando una orden o un paciente escribe ese nombre, el bot
          usa esa práctica sin preguntar.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2">
        {failed ? <p className="text-sm text-destructive">No se pudo eliminar. Intentá de nuevo.</p> : null}
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Escrito</TableHead>
              <TableHead>Práctica</TableHead>
              <TableHead>Abrev.</TableHead>
              <TableHead>Quién</TableHead>
              {data.can_edit ? <TableHead className="w-0" /> : null}
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.rows.map((alias) => (
              <TableRow key={alias.id}>
                <TableCell>«{alias.written}»</TableCell>
                <TableCell>{alias.nombre}</TableCell>
                <TableCell className="font-mono">{alias.abrev}</TableCell>
                <TableCell className="text-muted-foreground">{alias.operator ?? "—"}</TableCell>
                {data.can_edit ? (
                  <TableCell>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Olvidar «${alias.written}»`}
                      title="Olvidar"
                      onClick={() => setDeleting(alias)}
                    >
                      <Trash2Icon />
                    </Button>
                  </TableCell>
                ) : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>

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
              La próxima vez que aparezca, si coincide con varias prácticas, el bot vuelve a derivarlo para que una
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
    </Card>
  );
}
