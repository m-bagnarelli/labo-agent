import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  BookmarkIcon,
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
  aliasesApi,
  practicesApi,
  WEEKDAY_NAMES,
  WEEKDAYS,
  type AliasList,
  type Catalog,
  type CatalogApplied,
  type Practice,
  type PracticeAlias,
} from "../lib/practices";
import { pricesApi, type PriceRow } from "../lib/prices";
import { announceConfigChange } from "../lib/settings";
import { ApiError } from "../lib/types";
import { AliasDialog } from "./AliasDialog";
import { PracticeDetail } from "./PracticeDetail";
import { PracticesImport } from "./PracticesImport";
import { SettingsPage } from "./SettingsLayout";
import { TablePager } from "./TablePager";
import { WeekdayLetters } from "./WeekdayLetters";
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
import { Badge } from "@/components/ui/badge";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const EMPTY: Practice = {
  abrev: "",
  nombre: "",
  realization_days: [0, 1, 2, 3, 4],
  turnaround_days: 0,
  not_done: false,
};

// 1500 rows at once make typing in the search lag; pages keep the table short.
const PAGE_SIZE = 25;

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

type Notice = { tone: "ok" | "error"; text: string };

type Filter = "all" | "with" | "without";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "Todas" },
  { value: "with", label: "Con sinónimos" },
  { value: "without", label: "Sin sinónimos" },
];

const NO_ALIASES: PracticeAlias[] = [];
const NO_PRICES: PriceRow[] = [];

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
  const [filter, setFilter] = useState<Filter>("all");
  const [page, setPage] = useState(0);
  const [aliases, setAliases] = useState<AliasList | null>(null);
  const [aliasesFailed, setAliasesFailed] = useState(false);
  const [prices, setPrices] = useState<PriceRow[] | null>(null);
  // The practice whose detail is open, by abbreviation so it shows the reloaded row.
  const [detailAbrev, setDetailAbrev] = useState<string | null>(null);
  // The practice «Agregar sinónimo» was opened from.
  const [aliasFor, setAliasFor] = useState<Practice | null>(null);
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

  const loadAliases = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setAliases(await aliasesApi.list(signal));
        setAliasesFailed(false);
      } catch (err) {
        if (isAbortError(err)) return;
        if (err instanceof ApiError && err.status === 403) {
          onSessionLost();
          return;
        }
        setAliasesFailed(true);
      }
    },
    [onSessionLost],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    void loadAliases(controller.signal);
    // The detail's price line is a courtesy: a failure just leaves it out.
    pricesApi.list(controller.signal).then(
      (list) => setPrices(list.rows),
      () => {},
    );
    return () => controller.abort();
  }, [load, loadAliases]);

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
          async () => {
            await practicesApi.update(editing.abrev, draft);
            if (detailAbrev === editing.abrev) setDetailAbrev(draft.abrev);
          },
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
    const removed = await run(
      () => practicesApi.remove(row.abrev),
      `Eliminé ${row.nombre}.`,
      "No se pudo eliminar. Intentá de nuevo.",
    );
    if (removed && detailAbrev === row.abrev) setDetailAbrev(null);
  };

  const aliasesChanged = async () => {
    announceConfigChange();
    await loadAliases();
  };

  const removeAlias = async (alias: PracticeAlias) => {
    setNotice(null);
    try {
      await aliasesApi.remove(alias.id);
      setNotice({ tone: "ok", text: `Quité «${alias.written}».` });
    } catch (err) {
      if (err instanceof ApiError && err.status === 403 && err.detail === "invalid admin token") {
        onSessionLost();
        return;
      }
      setNotice({ tone: "error", text: "No se pudo quitar el sinónimo. Intentá de nuevo." });
    }
    await aliasesChanged();
  };

  const toggleDay = (day: number, on: boolean) =>
    setDraft((current) => ({
      ...current,
      realization_days: on
        ? [...current.realization_days, day].sort((a, b) => a - b)
        : current.realization_days.filter((d) => d !== day),
    }));

  const canEdit = Boolean(data?.can_edit);
  const canEditAliases = Boolean(aliases?.can_edit);
  const hasRows = Boolean(data && data.rows.length > 0);
  // Each practice's synonyms, by exact abbreviation: LabWin tells APB from APb.
  const aliasesByAbrev = useMemo(() => {
    const map = new Map<string, PracticeAlias[]>();
    for (const alias of aliases?.rows ?? []) {
      for (const practice of alias.practices) {
        const list = map.get(practice.abrev);
        if (list) list.push(alias);
        else map.set(practice.abrev, [alias]);
      }
    }
    return map;
  }, [aliases]);
  // abrev → the price rows that include it, alone or with others.
  const pricesByAbrev = useMemo(() => {
    const map = new Map<string, PriceRow[]>();
    for (const row of prices ?? []) {
      for (const practice of row.practices) {
        const list = map.get(practice.abrev);
        if (list) list.push(row);
        else map.set(practice.abrev, [row]);
      }
    }
    return map;
  }, [prices]);
  // Folded once per load: a search finds a practice by its synonyms too («T.S.H.» → Tirotrofina).
  const searchable = useMemo(
    () =>
      (data?.rows ?? []).map((row) => ({
        row,
        text: fold([row.abrev, row.nombre, ...(aliasesByAbrev.get(row.abrev) ?? []).map((a) => a.written)].join(" ")),
      })),
    [data, aliasesByAbrev],
  );
  const needle = fold(query.trim());
  const matching = searchable
    .filter(({ row, text }) => {
      if (needle && !text.includes(needle)) return false;
      const count = aliasesByAbrev.get(row.abrev)?.length ?? 0;
      if (filter === "with") return count > 0;
      if (filter === "without") return count === 0;
      return true;
    })
    .map(({ row }) => row);
  const detail = detailAbrev ? (data?.rows.find((row) => row.abrev === detailAbrev) ?? null) : null;
  const deletingAliases = deleting ? (aliasesByAbrev.get(deleting.abrev)?.length ?? 0) : 0;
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
        <section className="grid grid-cols-[minmax(0,1fr)] gap-3" aria-label="Prácticas">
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
                  onChange={(event) => {
                    setQuery(event.target.value);
                    setPage(0);
                  }}
                  placeholder="Buscar por denominación, abreviatura o sinónimo"
                  autoComplete="off"
                />
                <InputGroupAddon align="inline-start">
                  <SearchIcon />
                </InputGroupAddon>
              </InputGroup>
            </Field>
            {aliases ? (
              <Field className="w-auto">
                <FieldLabel htmlFor="practice-filter" className="sr-only">
                  Filtro
                </FieldLabel>
                <Select
                  value={filter}
                  onValueChange={(value) => {
                    setFilter(value as Filter);
                    setPage(0);
                  }}
                >
                  <SelectTrigger id="practice-filter" size="sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectGroup>
                      {FILTERS.map((option) => (
                        <SelectItem key={option.value} value={option.value}>
                          {option.label}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  </SelectContent>
                </Select>
              </Field>
            ) : null}
          </div>
          <div className="rounded-lg border bg-card">
            <Table>
              <TableHeader className="bg-muted/40">
                <TableRow>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Denominación</TableHead>
                  <TableHead className="w-28 px-3.5 text-xs text-muted-foreground">Abrev.</TableHead>
                  <TableHead className="w-48 px-3.5 text-xs text-muted-foreground">Días de realización</TableHead>
                  <TableHead className="w-28 px-3.5 text-right text-xs text-muted-foreground">Resultado</TableHead>
                  <TableHead className="w-24 px-3.5 text-right text-xs text-muted-foreground">Sinónimos</TableHead>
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
                    <TableCell colSpan={canEdit ? 6 : 5} className="h-16 text-center text-muted-foreground">
                      {needle ? `Ninguna práctica coincide con «${query.trim()}».` : "Ninguna práctica en este filtro."}
                    </TableCell>
                  </TableRow>
                ) : null}
                {shown.map((row) => (
                  <TableRow key={row.abrev} data-state={editing?.abrev === row.abrev ? "selected" : undefined}>
                    <TableCell className="px-3.5 whitespace-normal">
                      <button
                        type="button"
                        className="text-left underline-offset-4 hover:underline focus-visible:underline"
                        onClick={() => setDetailAbrev(row.abrev)}
                      >
                        {row.nombre}
                      </button>
                      {row.not_done ? (
                        <Badge variant="outline" className="ml-2 align-middle">
                          No se hace
                        </Badge>
                      ) : null}
                    </TableCell>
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
                    <TableCell className="tabular px-3.5 text-right font-mono text-xs">
                      <AliasCount count={aliases ? (aliasesByAbrev.get(row.abrev)?.length ?? 0) : null} />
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
                            <DropdownMenuItem onSelect={() => setDetailAbrev(row.abrev)}>
                              <BookmarkIcon />
                              Ver sinónimos
                            </DropdownMenuItem>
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
            <TablePager
              from={from}
              shown={shown.length}
              total={matching.length}
              pageIndex={pageIndex}
              pageCount={pageCount}
              onPage={setPage}
            />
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
              <Field orientation="horizontal">
                <Checkbox
                  id="practice-not-done"
                  checked={draft.not_done}
                  onCheckedChange={(checked) => setDraft((current) => ({ ...current, not_done: checked === true }))}
                />
                <FieldContent>
                  <FieldLabel htmlFor="practice-not-done">El laboratorio no la hace</FieldLabel>
                  <FieldDescription>
                    El asistente responde «En el laboratorio no hacemos …» y nunca la carga. Se mantiene al importar el
                    nomenclador.
                  </FieldDescription>
                </FieldContent>
              </Field>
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
              {deletingAliases > 0
                ? ` ${deletingAliases === 1 ? "Su sinónimo queda" : `Sus ${deletingAliases} sinónimos quedan`} apuntando a una práctica que ya no está en la lista.`
                : ""}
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

      <PracticeDetail
        practice={detail}
        aliases={detail ? (aliasesByAbrev.get(detail.abrev) ?? NO_ALIASES) : NO_ALIASES}
        canEditPractice={canEdit}
        canEditAliases={canEditAliases}
        aliasesStatus={aliasesFailed ? "failed" : aliases ? "ready" : "loading"}
        prices={prices && detail ? (pricesByAbrev.get(detail.abrev) ?? NO_PRICES) : null}
        onClose={() => setDetailAbrev(null)}
        onEdit={openForm}
        onAddAlias={setAliasFor}
        onRemoveAlias={removeAlias}
      />

      <AliasDialog
        open={aliasFor !== null}
        onOpenChange={(open) => {
          if (!open) setAliasFor(null);
        }}
        initial={aliasFor ? [{ abbreviation: aliasFor.abrev, name: aliasFor.nombre }] : []}
        onSaved={aliasesChanged}
        onSessionLost={onSessionLost}
      />
    </SettingsPage>
  );
}

/** How many synonyms lead to the practice; nothing while they load. */
function AliasCount({ count }: { count: number | null }) {
  if (count === null) return null;
  if (count === 0) return <span className="text-muted-foreground">—</span>;
  return <>{count}</>;
}
