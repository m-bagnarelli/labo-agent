import { useCallback, useEffect, useState, type FormEvent } from "react";
import { InfoIcon, PencilIcon, SearchIcon, Trash2Icon, TriangleAlertIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import {
  daysText,
  practicesApi,
  WEEKDAY_NAMES,
  WEEKDAYS,
  type Catalog,
  type CatalogApplied,
  type Practice,
} from "../lib/practices";
import { ApiError } from "../lib/types";
import { PracticeAliases } from "./PracticeAliases";
import { PracticesImport } from "./PracticesImport";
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
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldGroup, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const EMPTY: Practice = { abrev: "", nombre: "", realization_days: [0, 1, 2, 3, 4], turnaround_days: 0 };

// Rendering 1500 rows at once makes typing in the search lag; the search narrows it.
const MAX_SHOWN = 200;

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

type Notice = { tone: "ok" | "error"; text: string };

type Props = { onSessionLost: () => void };

/** The laboratory's practices as LabWin lists them, with the days each is done (ADR 0071). */
export function PracticesConfig({ onSessionLost }: Props) {
  const [data, setData] = useState<Catalog | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [draft, setDraft] = useState<Practice>(EMPTY);
  // The practice the form is updating; null while it adds.
  const [editing, setEditing] = useState<Practice | null>(null);
  const [deleting, setDeleting] = useState<Practice | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await practicesApi.list(signal));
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
    if (err instanceof ApiError && err.code === "duplicate_abbreviation") {
      setNotice({ tone: "error", text: "Ya hay una práctica con esa abreviatura." });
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

  const applyImport = async (apply: () => Promise<CatalogApplied>): Promise<CatalogApplied | null> => {
    setImportError(null);
    try {
      const result = await apply();
      setNotice({
        tone: "ok",
        text: `Importé ${result.total} prácticas: ${result.added} nuevas, ${result.changed} con cambios, ${result.removed} eliminadas.`,
      });
      await load();
      return result;
    } catch (err) {
      if (err instanceof ApiError && err.status === 403 && err.detail === "invalid admin token") {
        onSessionLost();
        return null;
      }
      setImportError(err instanceof ApiError ? err.detail : "No se pudo importar. Intentá de nuevo.");
      return null;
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
          () => practicesApi.update(editing.abrev, draft),
          `Actualicé ${draft.nombre}.`,
          "No se pudo actualizar. Intentá de nuevo.",
        )
      : await run(() => practicesApi.add(draft), `Agregué ${draft.nombre}.`, "No se pudo agregar. Intentá de nuevo.");
    if (saved) reset();
  };

  const edit = (row: Practice) => {
    setNotice(null);
    setEditing(row);
    setDraft(row);
    const field = document.getElementById("practice-nombre");
    field?.scrollIntoView({ block: "center" });
    field?.focus({ preventScroll: true });
  };

  const confirmDelete = async () => {
    const row = deleting;
    setDeleting(null);
    if (!row) return;
    const removed = await run(
      () => practicesApi.remove(row.abrev),
      `Eliminé ${row.nombre}.`,
      "No se pudo eliminar. Intentá de nuevo.",
    );
    if (removed && editing?.abrev === row.abrev) reset();
  };

  const toggleDay = (day: number, on: boolean) =>
    setDraft((current) => ({
      ...current,
      realization_days: on
        ? [...current.realization_days, day].sort((a, b) => a - b)
        : current.realization_days.filter((d) => d !== day),
    }));

  const canEdit = Boolean(data?.can_edit);
  const needle = fold(query.trim());
  const matching = (data?.rows ?? []).filter((row) => !needle || fold(`${row.abrev} ${row.nombre}`).includes(needle));
  const shown = matching.slice(0, MAX_SHOWN);

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-7xl grid-cols-[minmax(0,1fr)] gap-4 px-4 py-6 sm:px-6">
        <header className="flex flex-wrap items-center gap-2">
          <h2 className="font-heading text-xl font-semibold tracking-tight">Prácticas</h2>
          {canEdit ? (
            <div className="ml-auto">
              <PracticesImport
                onApply={applyImport}
                error={importError}
                highlight={data !== null && data.rows.length === 0}
              />
            </div>
          ) : null}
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
          {data && data.rows.length === 0 ? (
            <Alert>
              <InfoIcon />
              <AlertTitle>Todavía no hay prácticas</AlertTitle>
              <AlertDescription>
                Importá el «Listado de Nomenclador base» que exporta LabWin (CSV o Excel).
              </AlertDescription>
            </Alert>
          ) : null}
        </div>

        {loadFailed ? <p className="text-sm text-destructive">No se pudieron cargar las prácticas.</p> : null}
        {data === null && !loadFailed ? (
          <div className="grid gap-2">
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
          </div>
        ) : null}

        {data && canEdit && data.rows.length > 0 ? (
          <Card>
            <CardHeader>
              <CardTitle>{editing ? `Actualizar ${editing.nombre}` : "Agregar práctica"}</CardTitle>
            </CardHeader>
            <CardContent>
              <form method="post" onSubmit={submit}>
                <FieldGroup className="grid gap-4 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)] sm:items-end">
                  <Field>
                    <FieldLabel htmlFor="practice-nombre">
                      Denominación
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
                      onChange={(event) => setDraft((current) => ({ ...current, nombre: event.target.value }))}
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
                      maxLength={32}
                      autoComplete="off"
                      className="font-mono"
                      value={draft.abrev}
                      onChange={(event) => setDraft((current) => ({ ...current, abrev: event.target.value }))}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="practice-turnaround">Días hábiles para el resultado</FieldLabel>
                    <Input
                      id="practice-turnaround"
                      name="turnaround_days"
                      type="number"
                      min={0}
                      max={365}
                      inputMode="numeric"
                      className="tabular font-mono"
                      value={draft.turnaround_days}
                      onChange={(event) =>
                        setDraft((current) => ({
                          ...current,
                          turnaround_days: Math.max(0, Math.min(365, Number(event.target.value) || 0)),
                        }))
                      }
                    />
                  </Field>
                  <FieldSet className="sm:col-span-2">
                    <FieldLegend variant="label">Días de realización</FieldLegend>
                    <div className="flex flex-wrap gap-x-4 gap-y-2">
                      {WEEKDAYS.map((code, day) => (
                        <Field key={code} orientation="horizontal" className="w-auto">
                          <Checkbox
                            id={`practice-day-${code}`}
                            checked={draft.realization_days.includes(day)}
                            onCheckedChange={(checked) => toggleDay(day, checked === true)}
                          />
                          <FieldLabel htmlFor={`practice-day-${code}`} className="font-normal">
                            <abbr title={WEEKDAY_NAMES[day]} className="no-underline">
                              {code}
                            </abbr>
                          </FieldLabel>
                        </Field>
                      ))}
                    </div>
                  </FieldSet>
                  <div className="flex gap-2 sm:justify-end">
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

        <PracticeAliases onSessionLost={onSessionLost} />

        {data && data.rows.length > 0 ? (
          <section className="grid gap-2" aria-label="Prácticas">
            <div className="flex flex-wrap items-center gap-2">
              <Field className="w-full max-w-sm">
                <FieldLabel htmlFor="practice-search" className="sr-only">
                  Buscar
                </FieldLabel>
                <InputGroup>
                  <InputGroupInput
                    id="practice-search"
                    type="search"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="Denominación o abreviatura"
                    autoComplete="off"
                  />
                  <InputGroupAddon align="inline-start">
                    <SearchIcon />
                  </InputGroupAddon>
                </InputGroup>
              </Field>
              <p className="tabular ml-auto font-mono text-xs text-muted-foreground">
                {matching.length > shown.length
                  ? `${shown.length} de ${matching.length} · afiná la búsqueda`
                  : `${matching.length} de ${data.rows.length}`}
              </p>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Denominación</TableHead>
                  <TableHead>Abrev.</TableHead>
                  <TableHead>Días</TableHead>
                  <TableHead className="text-right">Resultado</TableHead>
                  {canEdit ? <TableHead className="w-0" /> : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((row) => (
                  <TableRow key={row.abrev} data-state={editing?.abrev === row.abrev ? "selected" : undefined}>
                    <TableCell>{row.nombre}</TableCell>
                    <TableCell className="font-mono">{row.abrev}</TableCell>
                    <TableCell className="font-mono text-xs">{daysText(row.realization_days) || "—"}</TableCell>
                    <TableCell className="tabular text-right font-mono">
                      {row.turnaround_days ? `${row.turnaround_days} d` : "—"}
                    </TableCell>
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
              El bot deja de saber qué días se hace y cuánto tarda el resultado.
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
