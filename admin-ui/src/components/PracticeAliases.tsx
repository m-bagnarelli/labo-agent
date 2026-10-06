import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Trash2Icon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { aliasesApi, type AliasList, type PracticeAlias } from "../lib/practices";
import { ApiError, type NomenRow } from "../lib/types";
import { NomenPicker } from "./NomenPicker";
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
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Props = { onSessionLost: () => void };

/**
 * Studies remembered for good: chosen in the dossier («usar siempre esta», ADR 0073) or added here by an admin, each
 * with one LabWin practice or several («UROCULTIVO» → RDC + TIP + ATB, ADR 0079).
 */
export function PracticeAliases({ onSessionLost }: Props) {
  const [data, setData] = useState<AliasList | null>(null);
  const [deleting, setDeleting] = useState<PracticeAlias | null>(null);
  const [failed, setFailed] = useState(false);
  const [written, setWritten] = useState("");
  const [picked, setPicked] = useState<NomenRow[]>([]);
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [pickerKey, setPickerKey] = useState(0);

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

  const add = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!written.trim() || picked.length === 0) return;
    setAdding(true);
    setAddError(null);
    try {
      await aliasesApi.add(
        written.trim(),
        picked.map((row) => row.abbreviation),
      );
      setWritten("");
      setPicked([]);
      setPickerKey((key) => key + 1);
      await load();
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) onSessionLost();
      else setAddError("No se pudo guardar. Revisá las prácticas e intentá de nuevo.");
    } finally {
      setAdding(false);
    }
  };

  if (!data || (data.rows.length === 0 && !data.can_edit)) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Nombres recordados</CardTitle>
        <CardDescription>
          Estudios elegidos en el expediente con «Usar siempre esta», o agregados acá: cuando una orden o un paciente
          escribe ese nombre, el bot usa esas prácticas sin preguntar. Un estudio puede ser varias prácticas (por
          ejemplo «Urocultivo»: recuento de colonias, tipificación y antibiograma).
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {data.can_edit ? (
          <form onSubmit={(event) => void add(event)} className="grid gap-3 rounded-lg border p-3">
            <FieldGroup className="gap-3">
              <Field>
                <FieldLabel htmlFor="alias-written">Estudio</FieldLabel>
                <Input
                  id="alias-written"
                  value={written}
                  onChange={(event) => setWritten(event.target.value)}
                  placeholder="Como lo escribe el médico, por ejemplo «Urocultivo»"
                  autoComplete="off"
                  maxLength={255}
                />
              </Field>
              <Field>
                <FieldLabel>Prácticas de LabWin</FieldLabel>
                <NomenPicker
                  key={pickerKey}
                  idPrefix="alias-practice"
                  search={(q) => aliasesApi.searchNomen(q)}
                  selected={picked}
                  onChange={setPicked}
                />
              </Field>
            </FieldGroup>
            {addError ? <p className="text-sm text-destructive">{addError}</p> : null}
            <div className="flex sm:justify-end">
              <Button type="submit" disabled={adding || !written.trim() || picked.length === 0}>
                Recordar
              </Button>
            </div>
          </form>
        ) : null}
        {failed ? <p className="text-sm text-destructive">No se pudo eliminar. Intentá de nuevo.</p> : null}
        {data.rows.length > 0 ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Estudio</TableHead>
                <TableHead>Prácticas</TableHead>
                <TableHead>Quién</TableHead>
                {data.can_edit ? <TableHead className="w-0" /> : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.rows.map((alias) => (
                <TableRow key={alias.id}>
                  <TableCell>«{alias.written}»</TableCell>
                  <TableCell>
                    <ul className="grid gap-0.5">
                      {alias.practices.map((practice) => (
                        <li key={practice.abrev}>
                          {practice.nombre}{" "}
                          <span className="font-mono text-xs text-muted-foreground">{practice.abrev}</span>
                        </li>
                      ))}
                    </ul>
                  </TableCell>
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
        ) : null}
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
    </Card>
  );
}
