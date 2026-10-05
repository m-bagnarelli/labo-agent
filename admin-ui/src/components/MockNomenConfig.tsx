import { useCallback, useEffect, useState, type FormEvent } from "react";
import { InfoIcon, PencilIcon, SearchIcon, Trash2Icon, TriangleAlertIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { mockNomenApi, type MockNomen, type Practice, type PracticeRow } from "../lib/mockNomen";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const EMPTY: Practice = { abrev: "", nombre: "", codigo: "", precio: "" };

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

function practiceOf(row: PracticeRow): Practice {
  return { abrev: row.abrev, nombre: row.nombre, codigo: row.codigo, precio: row.precio };
}

type Notice = { tone: "ok" | "error"; text: string };

type Props = { onSessionLost: () => void };

/** The mock LabWin's nomenclator the staging bot reads, editable row by row (ADR 0069). */
export function MockNomenConfig({ onSessionLost }: Props) {
  const [data, setData] = useState<MockNomen | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [draft, setDraft] = useState<Practice>(EMPTY);
  // The row the form is updating; null while it adds.
  const [editing, setEditing] = useState<PracticeRow | null>(null);
  const [deleting, setDeleting] = useState<PracticeRow | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [query, setQuery] = useState("");

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await mockNomenApi.list(signal));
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

  const failed = (err: unknown, fallback: string) => {
    if (err instanceof ApiError && err.status === 403 && err.detail === "invalid admin token") {
      onSessionLost();
      return;
    }
    if (err instanceof ApiError && err.code === "duplicate_name") {
      const existing = typeof err.data?.existing === "string" ? err.data.existing : null;
      setNotice({
        tone: "error",
        text: existing
          ? `Ya está ${existing}: el bot lo entiende como el mismo nombre.`
          : "Ya hay una práctica con ese nombre.",
      });
      return;
    }
    if (err instanceof ApiError && err.status === 404) {
      void load();
    }
    setNotice({ tone: "error", text: fallback });
  };

  const run = async (action: () => Promise<unknown>, done: string, fallback: string): Promise<boolean> => {
    setBusy(true);
    setNotice(null);
    try {
      await action();
      setNotice({ tone: "ok", text: done });
      await load();
      return true;
    } catch (err) {
      failed(err, fallback);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const reset = () => {
    setEditing(null);
    setDraft(EMPTY);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const saved = editing
      ? await run(
          () => mockNomenApi.update(editing.key, draft),
          `Actualicé ${draft.nombre}.`,
          "No se pudo actualizar. Intentá de nuevo.",
        )
      : await run(() => mockNomenApi.add(draft), `Agregué ${draft.nombre}.`, "No se pudo agregar. Intentá de nuevo.");
    if (saved) reset();
  };

  const edit = (row: PracticeRow) => {
    setNotice(null);
    setEditing(row);
    setDraft(practiceOf(row));
    const field = document.getElementById("practice-nombre");
    field?.scrollIntoView({ block: "center" });
    field?.focus({ preventScroll: true });
  };

  const confirmDelete = async () => {
    const row = deleting;
    setDeleting(null);
    if (!row) return;
    const removed = await run(
      () => mockNomenApi.remove(row.key),
      `Eliminé ${row.nombre}.`,
      "No se pudo eliminar. Intentá de nuevo.",
    );
    if (removed && editing?.key === row.key) reset();
  };

  const set = (field: keyof Practice, value: string) => setDraft((current) => ({ ...current, [field]: value }));

  const canEdit = Boolean(data?.can_edit);
  const needle = fold(query.trim());
  const rows = (data?.rows ?? []).filter(
    (row) => !needle || fold(`${row.abrev} ${row.nombre} ${row.codigo}`).includes(needle),
  );

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-7xl grid-cols-[minmax(0,1fr)] gap-4 px-4 py-6 sm:px-6">
        <header>
          <h2 className="font-heading text-xl font-semibold tracking-tight">Prácticas del LabWin de prueba</h2>
        </header>

        <div className="grid gap-2" aria-live="polite">
          {notice ? (
            <Alert variant={notice.tone === "error" ? "destructive" : "default"}>
              {notice.tone === "error" ? <TriangleAlertIcon /> : <InfoIcon />}
              <AlertTitle>{notice.text}</AlertTitle>
            </Alert>
          ) : null}
          {data && !canEdit ? (
            <Alert>
              <InfoIcon />
              <AlertTitle>Solo lectura</AlertTitle>
              <AlertDescription>Las prácticas las cambia un admin del laboratorio.</AlertDescription>
            </Alert>
          ) : null}
        </div>

        {loadFailed ? <p className="text-sm text-destructive">No se pudo cargar el nomenclador.</p> : null}
        {data === null && !loadFailed ? (
          <div className="grid gap-2">
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
          </div>
        ) : null}

        {data && canEdit ? (
          <Card>
            <CardHeader>
              <CardTitle>{editing ? `Actualizar ${editing.nombre}` : "Agregar práctica"}</CardTitle>
            </CardHeader>
            <CardContent>
              <form method="post" onSubmit={submit}>
                <FieldGroup className="grid gap-4 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
                  <Field>
                    <FieldLabel htmlFor="practice-nombre">
                      Nombre
                      {/* The input is `required`; screen readers announce it already. */}
                      <span aria-hidden="true" className="text-destructive">*</span>
                    </FieldLabel>
                    <Input
                      id="practice-nombre"
                      name="nombre"
                      required
                      maxLength={255}
                      autoComplete="off"
                      value={draft.nombre}
                      onChange={(event) => set("nombre", event.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="practice-abrev">
                      Abreviatura
                      <span aria-hidden="true" className="text-destructive">*</span>
                    </FieldLabel>
                    <Input
                      id="practice-abrev"
                      name="abrev"
                      required
                      maxLength={16}
                      autoComplete="off"
                      className="font-mono uppercase"
                      value={draft.abrev}
                      onChange={(event) => set("abrev", event.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="practice-codigo">Código</FieldLabel>
                    <Input
                      id="practice-codigo"
                      name="codigo"
                      maxLength={32}
                      inputMode="numeric"
                      autoComplete="off"
                      className="font-mono"
                      value={draft.codigo}
                      onChange={(event) => set("codigo", event.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="practice-precio">Precio</FieldLabel>
                    <Input
                      id="practice-precio"
                      name="precio"
                      maxLength={32}
                      inputMode="decimal"
                      autoComplete="off"
                      className="font-mono"
                      value={draft.precio}
                      onChange={(event) => set("precio", event.target.value)}
                    />
                  </Field>
                  <div className="flex gap-2">
                    {editing ? (
                      <Button type="button" variant="outline" disabled={busy} onClick={reset}>
                        Cancelar
                      </Button>
                    ) : null}
                    <Button type="submit" disabled={busy}>
                      {editing ? "Guardar" : "Agregar"}
                    </Button>
                  </div>
                </FieldGroup>
              </form>
            </CardContent>
          </Card>
        ) : null}

        {data ? (
          <section className="grid gap-2" aria-label="Nomenclador">
            <div className="flex flex-wrap items-center gap-2">
              <Field className="w-full max-w-sm">
                <FieldLabel htmlFor="nomen-search" className="sr-only">
                  Buscar
                </FieldLabel>
                <InputGroup>
                  <InputGroupInput
                    id="nomen-search"
                    type="search"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="Nombre, abreviatura o código"
                    autoComplete="off"
                  />
                  <InputGroupAddon align="inline-start">
                    <SearchIcon />
                  </InputGroupAddon>
                </InputGroup>
              </Field>
              <p className="tabular ml-auto font-mono text-xs text-muted-foreground">
                {`${rows.length} de ${data.rows.length}`}
              </p>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Nombre</TableHead>
                  <TableHead>Abrev.</TableHead>
                  <TableHead>Código</TableHead>
                  <TableHead>Precio</TableHead>
                  {canEdit ? <TableHead className="w-0" /> : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.key} data-state={editing?.key === row.key ? "selected" : undefined}>
                    <TableCell>{row.nombre}</TableCell>
                    <TableCell className="font-mono">{row.abrev}</TableCell>
                    <TableCell className="font-mono">{row.codigo}</TableCell>
                    <TableCell className="tabular font-mono">{row.precio}</TableCell>
                    {canEdit ? (
                      <TableCell>
                        <div className="flex gap-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            disabled={busy}
                            aria-label={`Actualizar ${row.nombre}`}
                            title="Actualizar"
                            onClick={() => edit(row)}
                          >
                            <PencilIcon />
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            disabled={busy}
                            aria-label={`Eliminar ${row.nombre}`}
                            title="Eliminar"
                            onClick={() => setDeleting(row)}
                          >
                            <Trash2Icon />
                          </Button>
                        </div>
                      </TableCell>
                    ) : null}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </section>
        ) : null}
      </div>

      <AlertDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Eliminar {deleting?.nombre}?</AlertDialogTitle>
            <AlertDialogDescription>
              Desde ahora, si una orden o un paciente la nombra, el bot no la va a reconocer.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void confirmDelete()}>
              Eliminar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </main>
  );
}
