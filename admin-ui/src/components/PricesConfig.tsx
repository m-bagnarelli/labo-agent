import { useCallback, useEffect, useMemo, useState } from "react";
import { EllipsisIcon, InfoIcon, PencilIcon, SearchIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { pesos, pricesApi, type PriceList, type PriceRow } from "../lib/prices";
import { ApiError } from "../lib/types";
import { PriceDialog } from "./PriceDialog";
import { SettingsPage } from "./SettingsLayout";
import { TablePager } from "./TablePager";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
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

const PAGE_SIZE = 25;

const COLLATOR = new Intl.Collator("es", { sensitivity: "base", numeric: true });

// The list's date as the laboratory dated it: a calendar day, not an instant.
const LIST_DATE = new Intl.DateTimeFormat("es-AR", { dateStyle: "long", timeZone: "UTC" });

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

type Filter = "all" | "priced" | "pending";

/** `#/config/precios?q=RDC`: the practice detail links here searching for its abbreviation. */
function queryFromHash(): string {
  const [, search = ""] = window.location.hash.split("?");
  return new URLSearchParams(search).get("q") ?? "";
}

type Props = { onSessionLost: () => void };

/** The laboratory's particular price list as it wrote it, and which studies the bot quotes (ADR 0096, 0097). */
export function PricesConfig({ onSessionLost }: Props) {
  const [data, setData] = useState<PriceList | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [query, setQuery] = useState(queryFromHash);
  const [filter, setFilter] = useState<Filter>("all");
  const [page, setPage] = useState(0);
  const [editing, setEditing] = useState<PriceRow | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await pricesApi.list(signal));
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

  // Sorted and folded once per load: a search finds a study by its practices too («RDC» → UROCULTIVO).
  const searchable = useMemo(
    () =>
      [...(data?.rows ?? [])]
        .sort((a, b) => COLLATOR.compare(a.written.trim(), b.written.trim()))
        .map((row) => ({
          row,
          text: fold([row.written, ...row.practices.flatMap((p) => [p.abrev, p.nombre])].join(" ")),
        })),
    [data],
  );
  const pendingCount = data?.rows.filter((row) => row.status === "pending").length ?? 0;
  const filters: { value: Filter; label: string }[] = [
    { value: "all", label: "Todos" },
    { value: "priced", label: "Con práctica" },
    { value: "pending", label: `Falta confirmar (${pendingCount})` },
  ];
  const needle = fold(query.trim());
  const matching = searchable
    .filter(({ row, text }) => (!needle || text.includes(needle)) && (filter === "all" || row.status === filter))
    .map(({ row }) => row);
  const pageCount = Math.max(1, Math.ceil(matching.length / PAGE_SIZE));
  const pageIndex = Math.min(page, pageCount - 1);
  const shown = matching.slice(pageIndex * PAGE_SIZE, (pageIndex + 1) * PAGE_SIZE);
  const from = matching.length === 0 ? 0 : pageIndex * PAGE_SIZE + 1;
  const hasRows = (data?.rows.length ?? 0) > 0;
  const canEdit = data?.can_edit ?? false;

  const saved = (row: PriceRow) => {
    setEditing(null);
    setData((current) =>
      current ? { ...current, rows: current.rows.map((other) => (other.key === row.key ? row : other)) } : current,
    );
    setNotice(
      row.status === "priced"
        ? `Guardado: el bot cita ${row.written.trim()} a ${pesos(row.amount)}.`
        : `Guardado: ${row.written.trim()} queda en «Falta confirmar».`,
    );
  };

  return (
    <SettingsPage
      title="Precios particulares"
      description="La lista de precios del laboratorio. El bot cita el precio de un estudio, con el nombre de la lista, solo cuando sabe a qué prácticas corresponde; si no, lo deriva al mostrador."
    >
      <div className="grid gap-2" aria-live="polite">
        {notice ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>{notice}</AlertTitle>
          </Alert>
        ) : null}
        {data && hasRows && !canEdit ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>Solo lectura</AlertTitle>
            <AlertDescription>Los precios los cambia un admin del laboratorio.</AlertDescription>
          </Alert>
        ) : null}
        {data && !hasRows ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>Todavía no hay lista de precios</AlertTitle>
            <AlertDescription>Mientras tanto, el bot responde que los precios se consultan en el mostrador.</AlertDescription>
          </Alert>
        ) : null}
        {data && pendingCount > 0 ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>
              {pendingCount === 1 ? "1 estudio" : `${pendingCount} estudios`} sin práctica confirmada
            </AlertTitle>
            <AlertDescription>
              El bot no cita su precio hasta que el laboratorio confirme a qué práctica corresponden.
            </AlertDescription>
          </Alert>
        ) : null}
      </div>

      {loadFailed ? <p className="text-sm text-destructive">No se pudo cargar la lista de precios.</p> : null}
      {data === null && !loadFailed ? (
        <div className="grid gap-2">
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
      ) : null}

      {data && hasRows ? (
        <section className="grid grid-cols-[minmax(0,1fr)] gap-3" aria-label="Precios particulares">
          {data.valid_from ? (
            <p className="text-sm text-muted-foreground">
              Lista del {LIST_DATE.format(new Date(data.valid_from))}
              {data.source ? <> · {data.source}</> : null}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            <Field className="w-full max-w-sm">
              <FieldLabel htmlFor="price-search" className="sr-only">
                Buscar
              </FieldLabel>
              <InputGroup>
                <InputGroupInput
                  id="price-search"
                  type="search"
                  value={query}
                  onChange={(event) => {
                    setQuery(event.target.value);
                    setPage(0);
                  }}
                  placeholder="Buscar por estudio, abreviatura o práctica"
                  autoComplete="off"
                />
                <InputGroupAddon align="inline-start">
                  <SearchIcon />
                </InputGroupAddon>
              </InputGroup>
            </Field>
            <Field className="w-auto">
              <FieldLabel htmlFor="price-filter" className="sr-only">
                Filtro
              </FieldLabel>
              <Select
                value={filter}
                onValueChange={(value) => {
                  setFilter(value as Filter);
                  setPage(0);
                }}
              >
                <SelectTrigger id="price-filter" size="sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    {filters.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                </SelectContent>
              </Select>
            </Field>
          </div>
          <div className="rounded-lg border bg-card">
            <Table>
              <TableHeader className="bg-muted/40">
                <TableRow>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Estudio</TableHead>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Prácticas</TableHead>
                  <TableHead className="w-28 px-3.5 text-right text-xs text-muted-foreground">Precio</TableHead>
                  <TableHead className="w-36 px-3.5 text-xs text-muted-foreground">Estado</TableHead>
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
                      {needle ? `Ningún estudio coincide con «${query.trim()}».` : "Ningún estudio en este filtro."}
                    </TableCell>
                  </TableRow>
                ) : null}
                {shown.map((row) => (
                  <TableRow key={row.key}>
                    <TableCell className="px-3.5 font-medium whitespace-normal">{row.written.trim()}</TableCell>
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
                    <TableCell className="tabular px-3.5 text-right font-mono text-xs">{pesos(row.amount)}</TableCell>
                    <TableCell className="px-3.5">
                      {row.status === "priced" ? (
                        <Badge variant="ok">El bot lo cita</Badge>
                      ) : (
                        <Badge variant="human">Falta confirmar</Badge>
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
                              aria-label={`Acciones para ${row.written.trim()}`}
                            >
                              <EllipsisIcon />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end" className="w-44">
                            <DropdownMenuItem
                              onSelect={() => {
                                setNotice(null);
                                setEditing(row);
                              }}
                            >
                              <PencilIcon />
                              Editar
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

      <PriceDialog
        row={editing}
        onClose={() => setEditing(null)}
        onSaved={saved}
        onGone={() => {
          setEditing(null);
          setNotice("Ese estudio ya no está en la lista: se cargó una lista nueva.");
          void load();
        }}
        onSessionLost={onSessionLost}
      />
    </SettingsPage>
  );
}
