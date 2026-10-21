import { useCallback, useEffect, useMemo, useState } from "react";
import { BookmarkIcon, EllipsisIcon, PencilIcon, PlusIcon, SearchIcon, Trash2Icon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { aliasesApi, type AliasList, type PracticeAlias } from "../lib/practices";
import { announceConfigChange } from "../lib/settings";
import { ApiError } from "../lib/types";
import { AliasCondition } from "./AliasCondition";
import { AliasDialog } from "./AliasDialog";
import { SettingsPage } from "./SettingsLayout";
import { TablePager } from "./TablePager";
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
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldLabel } from "@/components/ui/field";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Props = { onSessionLost: () => void };

// The laboratory's synonyms are about 1,300 rows: pages keep typing in the search quick.
const PAGE_SIZE = 25;

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

/**
 * Synonyms (`practice_aliases`, «studies remembered for good»): how a study is written → its LabWin practices. Saved in
 * the dossier («Guardar como sinónimo», ADR 0073), added here by an admin, or loaded from the laboratory's list
 * (`scripts.seed_practice_aliases`); one practice or several («UROCULTIVO» → RDC + TIP + ATB, ADR 0079).
 */
export function PracticeAliases({ onSessionLost }: Props) {
  const [data, setData] = useState<AliasList | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [deleting, setDeleting] = useState<PracticeAlias | null>(null);
  const [deleteFailed, setDeleteFailed] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<PracticeAlias | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);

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

  const saved = async () => {
    announceConfigChange();
    await load();
  };

  const canEdit = Boolean(data?.can_edit);
  const rows = useMemo(() => data?.rows ?? [], [data]);
  // Each row's text, folded once per load rather than on every keystroke.
  const searchable = useMemo(
    () =>
      rows.map((alias) => ({
        alias,
        text: fold(
          [alias.written, ...[...alias.practices, ...(alias.requires_any ?? [])].flatMap((p) => [p.abrev, p.nombre])].join(
            " ",
          ),
        ),
      })),
    [rows],
  );
  const needle = fold(query.trim());
  const matching = needle ? searchable.filter((row) => row.text.includes(needle)).map((row) => row.alias) : rows;
  const pageCount = Math.max(1, Math.ceil(matching.length / PAGE_SIZE));
  // A removal or a narrower search can leave the page past the end.
  const pageIndex = Math.min(page, pageCount - 1);
  const shown = matching.slice(pageIndex * PAGE_SIZE, (pageIndex + 1) * PAGE_SIZE);
  const from = matching.length === 0 ? 0 : pageIndex * PAGE_SIZE + 1;

  return (
    <SettingsPage
      title="Sinónimos de estudios"
      description="Cómo escriben un estudio los médicos y los pacientes, y qué prácticas de LabWin son. Cuando aparece uno de estos textos, el bot usa esas prácticas sin preguntar. Se suman desde el expediente con «Guardar como sinónimo» o desde acá."
      actions={
        canEdit ? (
          <Button type="button" size="sm" onClick={() => setAdding(true)}>
            <PlusIcon data-icon="inline-start" />
            Agregar sinónimo
          </Button>
        ) : null
      }
    >
      {loadFailed ? <p className="text-sm text-destructive">No se pudieron cargar los sinónimos.</p> : null}
      {deleteFailed ? (
        <p role="alert" className="text-sm text-destructive">
          No se pudo quitar. Intentá de nuevo.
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
            <EmptyTitle>Todavía no hay sinónimos</EmptyTitle>
            <EmptyDescription>
              Cuando un estudio no coincide con una sola práctica, el bot lo deriva para que una persona elija.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      ) : null}

      {data && data.rows.length > 0 ? (
        <section className="grid grid-cols-[minmax(0,1fr)] gap-3" aria-label="Sinónimos">
          <Field className="w-full max-w-sm">
            <FieldLabel htmlFor="alias-search" className="sr-only">
              Buscar
            </FieldLabel>
            <InputGroup>
              <InputGroupInput
                id="alias-search"
                type="search"
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value);
                  setPage(0);
                }}
                placeholder="Buscar por cómo lo escriben o por práctica"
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
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Cómo lo escriben</TableHead>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Prácticas de LabWin</TableHead>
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
                    <TableCell colSpan={canEdit ? 3 : 2} className="h-16 text-center text-muted-foreground">
                      Ningún sinónimo coincide con «{query.trim()}».
                    </TableCell>
                  </TableRow>
                ) : null}
                {shown.map((alias) => (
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
                      <AliasCondition requires={alias.requires_any} className="mt-1 block" />
                    </TableCell>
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
                            <DropdownMenuItem onSelect={() => setEditing(alias)}>
                              <PencilIcon />
                              Editar
                            </DropdownMenuItem>
                            <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(alias)}>
                              <Trash2Icon />
                              Quitar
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

      <AliasDialog open={adding} onOpenChange={setAdding} onSaved={saved} onSessionLost={onSessionLost} />
      <AliasDialog
        open={editing !== null}
        onOpenChange={(open) => {
          if (!open) setEditing(null);
        }}
        editing={editing}
        onSaved={saved}
        onSessionLost={onSessionLost}
      />

      <AlertDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Quitar «{deleting?.written}»?</AlertDialogTitle>
            <AlertDialogDescription>
              Se quita para todos los laboratorios. La próxima vez que aparezca, si no coincide con una sola práctica,
              el bot vuelve a derivarlo para que una persona elija.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void confirmDelete()}>
              Quitar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsPage>
  );
}
