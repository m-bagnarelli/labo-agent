import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  EllipsisIcon,
  InfoIcon,
  PencilIcon,
  PlusIcon,
  SearchIcon,
  Trash2Icon,
  TriangleAlertIcon,
} from "lucide-react";

import { isAbortError } from "../lib/api";
import {
  practicesApi,
  WEEKDAY_NAMES,
  WEEKDAYS,
  type Catalog,
  type CatalogApplied,
  type Practice,
} from "../lib/practices";
import { announceConfigChange } from "../lib/settings";
import { ApiError } from "../lib/types";
import { PracticesImport } from "./PracticesImport";
import { SettingsPage } from "./SettingsLayout";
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
import { Checkbox } from "@/components/ui/checkbox";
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
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Field, FieldGroup, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const EMPTY: Practice = { abrev: "", nombre: "", realization_days: [0, 1, 2, 3, 4], turnaround_days: 0 };

// 1500 rows at once make typing in the search lag; pages keep the table short.
const PAGE_SIZE = 25;

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

type Notice = { tone: "ok" | "error"; text: string };

/** The practice the form updates; null while it adds. */
type FormState = { editing: Practice | null };

type Props = { onSessionLost: () => void };

/** The laboratory's practices as LabWin lists them, with the days each is done (ADR 0071). */
export function PracticesConfig({ onSessionLost }: Props) {
  const [data, setData] = useState<Catalog | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [draft, setDraft] = useState<Practice>(EMPTY);
  const [form, setForm] = useState<FormState | null>(null);
  const [deleting, setDeleting] = useState<Practice | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const editing = form?.editing ?? null;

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
      announceConfigChange();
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
      announceConfigChange();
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

  const openForm = (row: Practice | null) => {
    setNotice(null);
    setDraft(row ?? EMPTY);
    setForm({ editing: row });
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
    if (saved) setForm(null);
  };

  const confirmDelete = async () => {
    const row = deleting;
    setDeleting(null);
    if (!row) return;
    await run(() => practicesApi.remove(row.abrev), `Eliminé ${row.nombre}.`, "No se pudo eliminar. Intentá de nuevo.");
  };

  const toggleDay = (day: number, on: boolean) =>
    setDraft((current) => ({
      ...current,
      realization_days: on
        ? [...current.realization_days, day].sort((a, b) => a - b)
        : current.realization_days.filter((d) => d !== day),
    }));

  const canEdit = Boolean(data?.can_edit);
  const hasRows = Boolean(data && data.rows.length > 0);
  const needle = fold(query.trim());
  const matching = (data?.rows ?? []).filter((row) => !needle || fold(`${row.abrev} ${row.nombre}`).includes(needle));
  const pageCount = Math.max(1, Math.ceil(matching.length / PAGE_SIZE));
  // A delete or a narrower search can leave the page past the end.
  const pageIndex = Math.min(page, pageCount - 1);
  const shown = matching.slice(pageIndex * PAGE_SIZE, (pageIndex + 1) * PAGE_SIZE);
  const from = matching.length === 0 ? 0 : pageIndex * PAGE_SIZE + 1;

  return (
    <SettingsPage
      title="Prácticas"
      description="El nomenclador de LabWin que usa el bot: qué días se hace cada práctica y en cuántos días hábiles está el resultado."
      actions={
        canEdit ? (
          <>
            <PracticesImport onApply={applyImport} error={importError} highlight={data !== null && !hasRows} />
            {hasRows ? (
              <Button type="button" size="sm" onClick={() => openForm(null)}>
                <PlusIcon data-icon="inline-start" />
                Agregar práctica
              </Button>
            ) : null}
          </>
        ) : null
      }
    >
      <div className="grid gap-2" aria-live="polite">
        {notice && form === null ? (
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
        {data && !hasRows ? (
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

      {data && hasRows ? (
        <section className="grid gap-3" aria-label="Prácticas">
          <Field className="w-full max-w-sm">
            <FieldLabel htmlFor="practice-search" className="sr-only">
              Buscar
            </FieldLabel>
            <InputGroup>
              <InputGroupInput
                id="practice-search"
                type="search"
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value);
                  setPage(0);
                }}
                placeholder="Buscar por denominación o abreviatura"
                autoComplete="off"
              />
              <InputGroupAddon align="inline-start">
                <SearchIcon />
              </InputGroupAddon>
            </InputGroup>
          </Field>
          <div className="rounded-lg border bg-card">
            <Table>
              <TableHeader className="bg-muted/40">
                <TableRow>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Denominación</TableHead>
                  <TableHead className="w-28 px-3.5 text-xs text-muted-foreground">Abrev.</TableHead>
                  <TableHead className="w-48 px-3.5 text-xs text-muted-foreground">Días de realización</TableHead>
                  <TableHead className="w-28 px-3.5 text-right text-xs text-muted-foreground">Resultado</TableHead>
                  {canEdit ? (
                    <TableHead className="w-12">
                      <span className="sr-only">Acciones</span>
                    </TableHead>
                  ) : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={canEdit ? 5 : 4} className="h-16 text-center text-muted-foreground">
                      Ninguna práctica coincide con «{query.trim()}».
                    </TableCell>
                  </TableRow>
                ) : null}
                {shown.map((row) => (
                  <TableRow key={row.abrev} data-state={editing?.abrev === row.abrev ? "selected" : undefined}>
                    <TableCell className="px-3.5">{row.nombre}</TableCell>
                    <TableCell className="px-3.5 font-mono text-xs text-muted-foreground">{row.abrev}</TableCell>
                    <TableCell className="px-3.5">
                      <WeekdayLetters days={row.realization_days} />
                    </TableCell>
                    <TableCell className="tabular px-3.5 text-right font-mono text-xs">
                      {row.turnaround_days ? (
                        `${row.turnaround_days} ${row.turnaround_days === 1 ? "día" : "días"}`
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </TableCell>
                    {canEdit ? (
                      <TableCell className="py-1">
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon-sm"
                              disabled={busy}
                              aria-label={`Acciones para ${row.nombre}`}
                            >
                              <EllipsisIcon />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end" className="w-44">
                            <DropdownMenuItem onSelect={() => openForm(row)}>
                              <PencilIcon />
                              Editar
                            </DropdownMenuItem>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(row)}>
                              <Trash2Icon />
                              Eliminar
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </TableCell>
                    ) : null}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t px-3.5 py-2">
              <p className="tabular font-mono text-xs text-muted-foreground">
                {from}–{from === 0 ? 0 : from + shown.length - 1} de {matching.length}
              </p>
              <nav aria-label="Paginación" className="flex items-center gap-1.5">
                <p className="tabular mr-1 text-xs text-muted-foreground">
                  Página {pageIndex + 1} de {pageCount}
                </p>
                <Button
                  type="button"
                  variant="outline"
                  size="icon-sm"
                  aria-label="Página anterior"
                  disabled={pageIndex === 0}
                  onClick={() => setPage(pageIndex - 1)}
                >
                  <ChevronLeftIcon />
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="icon-sm"
                  aria-label="Página siguiente"
                  disabled={pageIndex >= pageCount - 1}
                  onClick={() => setPage(pageIndex + 1)}
                >
                  <ChevronRightIcon />
                </Button>
              </nav>
            </div>
          </div>
        </section>
      ) : null}

      <Dialog
        open={form !== null}
        onOpenChange={(open) => {
          if (!open) setForm(null);
        }}
      >
        <DialogContent className="sm:max-w-lg">
          <form method="post" onSubmit={(event) => void submit(event)} className="grid gap-5">
            <DialogHeader>
              <DialogTitle>{editing ? `Editar ${editing.nombre}` : "Agregar práctica"}</DialogTitle>
              <DialogDescription>Como figura en el nomenclador de LabWin.</DialogDescription>
            </DialogHeader>
            <FieldGroup className="gap-4">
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
              <div className="grid gap-4 sm:grid-cols-2">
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
              </div>
              <FieldSet>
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
            </FieldGroup>
            {notice?.tone === "error" ? (
              <p role="alert" className="text-sm text-destructive">
                {notice.text}
              </p>
            ) : null}
            <DialogFooter>
              <DialogClose asChild>
                <Button type="button" variant="outline" disabled={busy}>
                  Cancelar
                </Button>
              </DialogClose>
              <Button type="submit" disabled={busy}>
                {editing ? "Guardar" : "Agregar"}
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
    </SettingsPage>
  );
}

const LETTERS = ["L", "M", "M", "J", "V", "S", "D"];

/** The week as seven letters, the practice's days in ink and the rest faint. */
function WeekdayLetters({ days }: { days: number[] }) {
  if (days.length === 0) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex gap-0.5 font-mono text-xs">
      <span className="sr-only">{days.map((day) => WEEKDAY_NAMES[day]).join(", ")}</span>
      {WEEKDAYS.map((code, day) => (
        <span
          key={code}
          aria-hidden="true"
          className={days.includes(day) ? "w-4 text-center font-medium" : "w-4 text-center text-muted-foreground/40"}
        >
          {LETTERS[day]}
        </span>
      ))}
    </span>
  );
}
