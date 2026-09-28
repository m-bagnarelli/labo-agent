import { useCallback, useEffect, useState } from "react";
import { DownloadIcon, InfoIcon, PlusIcon, SearchIcon, TriangleAlertIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import {
  coverageApi,
  findingText,
  writeErrorMessage,
  type CoverageEntryOut,
  type CoverageList,
  type LabwinStatus,
  type WriteResult,
} from "../lib/coverage";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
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
import { CoverageEditor, type SaveRequest } from "./CoverageEditor";
import { CoverageHistory } from "./CoverageHistory";
import { CoverageImport } from "./CoverageImport";
import { CoverageProbe } from "./CoverageProbe";

type Filter = "all" | "missing" | "unknown_code";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "Todas" },
  { value: "missing", label: "Sin código LabWin" },
  { value: "unknown_code", label: "Código que LabWin no tiene" },
];

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

function CodeCell({ entry }: { entry: CoverageEntryOut }) {
  const status: LabwinStatus = entry.labwin_status;
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {entry.labwin_code ? <span className="font-mono">{entry.labwin_code}</span> : null}
      {status === "missing" ? <Badge variant="destructive">Sin código</Badge> : null}
      {status === "unknown_code" ? <Badge variant="destructive">No está en LabWin</Badge> : null}
    </span>
  );
}

type Notice = { tone: "ok" | "error"; text: string; findings?: string[] };

type Props = { onSessionLost: () => void };

/** The insurer list the bot answers coverage from (ADR 0067). */
export function CoverageConfig({ onSessionLost }: Props) {
  const [list, setList] = useState<CoverageList | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [editing, setEditing] = useState<{ entry: CoverageEntryOut | null } | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const next = await coverageApi.list(signal);
        setList(next);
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

  /** Run a write; show the outcome; resolve null when it failed. */
  const write = useCallback(
    async (run: () => Promise<WriteResult>, dryRun: boolean, done: string): Promise<WriteResult | null> => {
      try {
        const result = await run();
        if (!dryRun) {
          setNotice({ tone: "ok", text: done, findings: result.findings.map(findingText) });
          await load();
        }
        return result;
      } catch (err) {
        if (err instanceof ApiError) {
          if (err.status === 403 && err.detail === "invalid admin token") {
            onSessionLost();
            return null;
          }
          if (err.code === "revision_conflict") await load();
          setNotice({ tone: "error", text: writeErrorMessage(err.code, err.data) ?? err.detail });
        } else {
          setNotice({ tone: "error", text: "No se pudo guardar. Intentá de nuevo." });
        }
        return null;
      }
    },
    [load, onSessionLost],
  );

  const open = (next: { entry: CoverageEntryOut | null }) => {
    setNotice(null);
    setEditing(next);
  };
  const errorText = notice?.tone === "error" ? notice.text : null;

  const revision = list?.revision ?? null;
  const canEdit = Boolean(list?.can_edit) && revision !== null;
  const editingEntry = editing?.entry ?? null;

  const save = ({ entry, dryRun }: SaveRequest) =>
    editingEntry
      ? write(() => coverageApi.update(editingEntry.key, entry, revision, dryRun), dryRun, `Guardé ${entry.name}.`)
      : write(() => coverageApi.create(entry, revision, dryRun), dryRun, `Agregué ${entry.name}.`);

  const remove = async () => {
    if (!editingEntry) return false;
    const result = await write(
      () => coverageApi.remove(editingEntry.key, revision),
      false,
      `Eliminé ${editingEntry.name}.`,
    );
    return result !== null;
  };

  const restore = (id: number, confirm: number | null, dryRun: boolean) =>
    revision === null
      ? Promise.resolve(null)
      : write(() => coverageApi.restore(id, revision, confirm, dryRun), dryRun, "Restauré esa versión.");

  const needle = fold(query.trim());
  const entries = (list?.entries ?? []).filter((entry) => {
    if (filter !== "all" && entry.labwin_status !== filter) return false;
    if (!needle) return true;
    return fold(`${entry.name} ${entry.acronym} ${entry.labwin_code}`).includes(needle);
  });
  const missingCount = list?.entries.filter((e) => e.labwin_status === "missing").length ?? 0;

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-4 px-4 py-6 sm:px-6">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div className="grid gap-1">
            <h2 className="font-heading text-xl font-semibold tracking-tight">Obras sociales</h2>
            <p className="text-sm text-muted-foreground">
              Con qué coberturas trabaja el laboratorio: el bot responde y valida las órdenes con esta lista.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <CoverageProbe />
            <CoverageHistory revision={revision} canEdit={canEdit} error={errorText} onRestore={restore} />
            {list?.can_edit ? (
              <CoverageImport
                error={errorText}
                highlight={revision === null}
                onApply={(run) => write(run, false, "Importé la lista.")}
              />
            ) : null}
            <Button asChild variant="outline" size="sm">
              <a href={coverageApi.exportUrl} download>
                <DownloadIcon data-icon="inline-start" />
                Exportar
              </a>
            </Button>
            {canEdit ? (
              <Button type="button" size="sm" onClick={() => open({ entry: null })}>
                <PlusIcon data-icon="inline-start" />
                Agregar
              </Button>
            ) : null}
          </div>
        </header>

        <CoverageNotices notice={notice} list={list} missingCount={missingCount} />

        <div className="flex flex-wrap items-center gap-2">
          <Field className="w-full max-w-sm">
            <FieldLabel htmlFor="coverage-search" className="sr-only">
              Buscar
            </FieldLabel>
            <InputGroup>
              <InputGroupInput
                id="coverage-search"
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Nombre, sigla o código"
                autoComplete="off"
              />
              <InputGroupAddon align="inline-start">
                <SearchIcon />
              </InputGroupAddon>
            </InputGroup>
          </Field>
          <Field className="w-auto">
            <FieldLabel htmlFor="coverage-filter" className="sr-only">
              Filtro
            </FieldLabel>
            <Select value={filter} onValueChange={(value) => setFilter(value as Filter)}>
              <SelectTrigger id="coverage-filter" size="sm">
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
          <p className="tabular ml-auto font-mono text-xs text-muted-foreground">
            {list ? `${entries.length} de ${list.entries.length}` : null}
          </p>
        </div>

        {loadFailed ? <p className="text-sm text-destructive">No se pudo cargar la lista.</p> : null}
        {list === null && !loadFailed ? (
          <div className="grid gap-2">
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
          </div>
        ) : null}
        {list && list.entries.length > 0 ? (
          <div className="rounded-lg border bg-card">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Obra social</TableHead>
                  <TableHead>Código LabWin</TableHead>
                  <TableHead>Autorización</TableHead>
                  <TableHead className="text-right">Vigencia</TableHead>
                  <TableHead>Foto</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {entries.map((entry) => (
                  <TableRow
                    key={entry.key}
                    className="cursor-pointer"
                    onClick={() => open({ entry })}
                  >
                    <TableCell className="max-w-md whitespace-normal">
                      <button
                        type="button"
                        className="text-left font-medium underline-offset-4 hover:underline focus-visible:underline"
                        onClick={(event) => {
                          event.stopPropagation();
                          open({ entry });
                        }}
                      >
                        {entry.name}
                      </button>
                      {entry.acronym ? <p className="text-xs text-muted-foreground">{entry.acronym}</p> : null}
                    </TableCell>
                    <TableCell>
                      <CodeCell entry={entry} />
                    </TableCell>
                    <TableCell>{entry.requires_authorization ? "Requiere" : <span className="text-muted-foreground">—</span>}</TableCell>
                    <TableCell className="tabular text-right">
                      {entry.order_validity_days !== null ? (
                        `${entry.order_validity_days} días`
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </TableCell>
                    <TableCell>
                      {entry.accepts_photo_order ? "Sí" : <Badge variant="secondary">No</Badge>}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {entries.length === 0 ? (
              <p className="p-4 text-sm text-muted-foreground">Nada coincide con la búsqueda.</p>
            ) : null}
          </div>
        ) : null}
      </div>
      <CoverageEditor
        entry={editingEntry}
        open={editing !== null}
        canEdit={canEdit}
        error={errorText}
        onOpenChange={(next) => {
          if (!next) setEditing(null);
        }}
        onSave={save}
        onDelete={remove}
      />
    </main>
  );
}

type NoticesProps = { notice: Notice | null; list: CoverageList | null; missingCount: number };

/** Outcome of the last write, and the list's standing warnings. */
function CoverageNotices({ notice, list, missingCount }: NoticesProps) {
  return (
    <div className="grid gap-2" aria-live="polite">
      {notice ? (
        <Alert variant={notice.tone === "error" ? "destructive" : "default"}>
          {notice.tone === "error" ? <TriangleAlertIcon /> : <InfoIcon />}
          <AlertTitle>{notice.text}</AlertTitle>
          {notice.findings && notice.findings.length > 0 ? (
            <AlertDescription>
              <ul className="list-disc pl-4">
                {notice.findings.map((message) => (
                  <li key={message}>{message}</li>
                ))}
              </ul>
            </AlertDescription>
          ) : null}
        </Alert>
      ) : null}
      {list && list.revision === null ? (
        <Alert>
          <InfoIcon />
          <AlertTitle>Todavía no hay lista de obras sociales</AlertTitle>
          <AlertDescription>
            Mientras tanto, cuando un paciente pregunta por su cobertura el bot lo deriva a una persona.
            Cargala con «Importar» (sirve un Excel o el link de la planilla).
          </AlertDescription>
        </Alert>
      ) : null}
      {list && list.revision !== null && !list.can_edit ? (
        <Alert>
          <InfoIcon />
          <AlertTitle>Solo lectura</AlertTitle>
          <AlertDescription>Los cambios los hace un admin del laboratorio.</AlertDescription>
        </Alert>
      ) : null}
      {list && list.revision !== null && !list.labwin_checked ? (
        <Alert>
          <TriangleAlertIcon />
          <AlertTitle>No se pudo consultar LabWin</AlertTitle>
          <AlertDescription>Los códigos se muestran sin verificar.</AlertDescription>
        </Alert>
      ) : null}
      {missingCount > 0 ? (
        <Alert>
          <TriangleAlertIcon />
          <AlertTitle>
            {missingCount === 1 ? "1 obra social sin código LabWin" : `${missingCount} obras sociales sin código LabWin`}
          </AlertTitle>
          <AlertDescription>Las altas con esas coberturas se derivan a una persona.</AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}
