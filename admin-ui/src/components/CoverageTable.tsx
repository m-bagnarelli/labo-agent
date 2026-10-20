import { useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  flexRender,
  getCoreRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type Column,
  type ColumnDef,
  type PaginationState,
  type SortingState,
} from "@tanstack/react-table";
import {
  ArrowDownIcon,
  ArrowUpDownIcon,
  ArrowUpIcon,
  CameraOffIcon,
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ChevronsLeftIcon,
  ChevronsRightIcon,
} from "lucide-react";

import { PAGE_SIZES, type CoverageEntryOut } from "../lib/coverage";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { WhatsAppText } from "./WhatsAppText";

const NAME_COLLATOR = new Intl.Collator("es", { sensitivity: "base" });

function Muted() {
  return <span className="text-muted-foreground">—</span>;
}

function SortHeader({ column, label, end }: { column: Column<CoverageEntryOut>; label: string; end?: boolean }) {
  const sorted = column.getIsSorted();
  const Icon = sorted === "asc" ? ArrowUpIcon : sorted === "desc" ? ArrowDownIcon : ArrowUpDownIcon;
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className={cn(
        "h-7 text-xs text-muted-foreground",
        end ? "-mr-2.5 ml-auto" : "-ml-2.5",
        sorted && "text-foreground",
      )}
      onClick={column.getToggleSortingHandler()}
    >
      {label}
      <Icon data-icon="inline-end" className={sorted ? undefined : "opacity-40"} />
    </Button>
  );
}

/**
 * The name, cut to two lines. Long names differ at the end («…INDUSTRIA
 * LECHERA» vs «…MADERERA»), so two lines keep most of them apart; when it is
 * still cut, a tooltip shows it whole (the editor always does).
 */
function ClampedName({ entry, onOpen }: { entry: CoverageEntryOut; onOpen: (entry: CoverageEntryOut) => void }) {
  const ref = useRef<HTMLButtonElement>(null);
  const [cut, setCut] = useState(false);

  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => setCut(node.scrollHeight > node.clientHeight + 1);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [entry.name]);

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          ref={ref}
          type="button"
          className="line-clamp-2 w-64 min-w-56 text-left font-medium whitespace-normal break-words underline-offset-4 hover:underline focus-visible:underline"
          onClick={(event) => {
            event.stopPropagation();
            onOpen(entry);
          }}
        >
          {entry.name}
        </button>
      </TooltipTrigger>
      {/* Mounted always (so the button keeps its node); content only when cut. */}
      {cut ? (
        <TooltipContent side="top" align="start" className="max-w-sm">
          {entry.name}
        </TooltipContent>
      ) : null}
    </Tooltip>
  );
}

/** Why the bot cannot load this insurer in LabWin; the codes themselves are in the editor. */
function CodeStatus({ entry }: { entry: CoverageEntryOut }) {
  if (entry.labwin_status === "missing") return <Badge variant="destructive">Sin código LabWin</Badge>;
  if (entry.labwin_status === "unknown_code") return <Badge variant="destructive">No está en LabWin</Badge>;
  return null;
}

/** «Acepta foto»: the exception (no) is what stands out; yes is a quiet check. */
function PhotoCell({ accepts }: { accepts: boolean }) {
  if (!accepts) {
    return (
      <Badge variant="human">
        <CameraOffIcon data-icon="inline-start" />
        No
      </Badge>
    );
  }
  return (
    <>
      <CheckIcon aria-hidden className="inline-block size-4 align-middle text-muted-foreground" />
      <span className="sr-only">Sí</span>
    </>
  );
}

/** «Requiere autorización»: the exception (yes) is what stands out; no is a dash. */
function AuthorizationCell({ required }: { required: boolean }) {
  if (required) return <Badge variant="outline">Sí</Badge>;
  return (
    <>
      <span aria-hidden className="text-muted-foreground">
        —
      </span>
      <span className="sr-only">No</span>
    </>
  );
}

/** The lab's sheet columns, in the sheet's order; the Mutual and LabWin codes live in the editor. */
function columns(onOpen: (entry: CoverageEntryOut) => void): ColumnDef<CoverageEntryOut>[] {
  return [
    {
      id: "name",
      accessorFn: (entry) => entry.name,
      sortingFn: (a, b) => NAME_COLLATOR.compare(a.original.name, b.original.name),
      header: ({ column }) => <SortHeader column={column} label="Nombre" />,
      // The code status stays in sight: the «Sin código LabWin» filters list rows by it.
      cell: ({ row }) => (
        <div className="flex flex-col items-start gap-1">
          <ClampedName entry={row.original} onOpen={onOpen} />
          <CodeStatus entry={row.original} />
        </div>
      ),
    },
    {
      id: "acronym",
      enableSorting: false,
      header: "Sigla",
      cell: ({ row }) =>
        row.original.acronym ? (
          <span className="line-clamp-2 max-w-40 whitespace-normal text-muted-foreground" title={row.original.acronym}>{row.original.acronym}</span>
        ) : (
          <Muted />
        ),
    },
    {
      id: "conditions_text",
      enableSorting: false,
      header: "Condiciones de atención",
      cell: ({ row }) =>
        row.original.conditions_text ? (
          <WhatsAppText
            text={row.original.conditions_text}
            className="line-clamp-2 min-w-48 max-w-sm text-xs text-muted-foreground"
          />
        ) : (
          <Muted />
        ),
    },
    {
      id: "requires_authorization",
      enableSorting: false,
      header: "Requiere autorización",
      meta: { align: "center" },
      cell: ({ row }) => <AuthorizationCell required={row.original.requires_authorization} />,
    },
    {
      id: "order_validity_days",
      accessorFn: (entry) => entry.order_validity_days ?? undefined,
      sortUndefined: "last",
      header: ({ column }) => <SortHeader column={column} label="Vencimiento (días)" end />,
      meta: { align: "end" },
      cell: ({ row }) => row.original.order_validity_days ?? <Muted />,
    },
    {
      id: "accepts_photo_order",
      enableSorting: false,
      header: "Acepta foto",
      meta: { align: "center" },
      cell: ({ row }) => <PhotoCell accepts={row.original.accepts_photo_order} />,
    },
  ];
}

const ARIA_SORT = { asc: "ascending", desc: "descending" } as const;

function alignOf(column: Column<CoverageEntryOut>): string | undefined {
  return (column.columnDef.meta as { align?: "end" | "center" } | undefined)?.align;
}

type Props = {
  /** Already searched and filtered. */
  entries: CoverageEntryOut[];
  pagination: PaginationState;
  onPaginationChange: (next: PaginationState) => void;
  onOpen: (entry: CoverageEntryOut) => void;
};

/** The insurer list as a shadcn Data Table in the lab's sheet order and
 * columns: sortable (a third click returns to the sheet order), paginated. */
export function CoverageTable({ entries, pagination, onPaginationChange, onOpen }: Props) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const cols = useMemo(() => columns(onOpen), [onOpen]);
  // A delete or a narrower search can leave the page past the end.
  const pageCount = Math.max(1, Math.ceil(entries.length / pagination.pageSize));
  const state = {
    sorting,
    pagination: { ...pagination, pageIndex: Math.min(pagination.pageIndex, pageCount - 1) },
  };

  const table = useReactTable({
    data: entries,
    columns: cols,
    state,
    getRowId: (entry) => entry.key,
    onSortingChange: (updater) => {
      setSorting(updater);
      onPaginationChange({ ...state.pagination, pageIndex: 0 });
    },
    onPaginationChange: (updater) =>
      onPaginationChange(typeof updater === "function" ? updater(state.pagination) : updater),
    autoResetPageIndex: false,
    // First click is always A→Z / low→high, numbers included.
    sortDescFirst: false,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
  });

  const { pageIndex, pageSize } = state.pagination;
  const from = entries.length === 0 ? 0 : pageIndex * pageSize + 1;
  const to = Math.min(entries.length, (pageIndex + 1) * pageSize);

  return (
    <div className="rounded-lg border bg-card">
      <Table>
        <TableHeader className="bg-muted/40">
          {table.getHeaderGroups().map((group) => (
            <TableRow key={group.id}>
              {group.headers.map((header) => {
                const sorted = header.column.getIsSorted();
                const align = alignOf(header.column);
                return (
                  <TableHead
                    key={header.id}
                    aria-sort={sorted ? ARIA_SORT[sorted] : header.column.getCanSort() ? "none" : undefined}
                    className={cn(
                      "px-3.5 text-xs text-muted-foreground",
                      align === "end" && "text-right",
                      align === "center" && "text-center",
                    )}
                  >
                    {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                  </TableHead>
                );
              })}
            </TableRow>
          ))}
        </TableHeader>
        <TableBody>
          {table.getRowModel().rows.length === 0 ? (
            <TableRow>
              <TableCell colSpan={cols.length} className="h-16 text-center text-muted-foreground">
                Nada coincide con la búsqueda.
              </TableCell>
            </TableRow>
          ) : (
            table.getRowModel().rows.map((row) => (
              <TableRow key={row.id} className="cursor-pointer" onClick={() => onOpen(row.original)}>
                {row.getVisibleCells().map((cell) => {
                  const align = alignOf(cell.column);
                  return (
                    <TableCell
                      key={cell.id}
                      className={cn(
                        "px-3.5",
                        align === "end" && "tabular text-right",
                        align === "center" && "text-center",
                      )}
                    >
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </TableCell>
                  );
                })}
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t px-3.5 py-2">
        <p className="tabular font-mono text-xs text-muted-foreground">
          {from}–{to} de {entries.length}
        </p>
        <div className="flex flex-wrap items-center gap-4">
          <div className="flex items-center gap-2">
            <Label htmlFor="coverage-page-size" className="text-xs font-normal text-muted-foreground">
              Filas por página
            </Label>
            <Select
              value={String(pageSize)}
              onValueChange={(value) => onPaginationChange({ pageIndex: 0, pageSize: Number(value) })}
            >
              <SelectTrigger id="coverage-page-size" size="sm" className="w-20">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  {PAGE_SIZES.map((size) => (
                    <SelectItem key={size} value={String(size)}>
                      {size}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
          </div>
          <p className="tabular text-xs text-muted-foreground">
            Página {pageIndex + 1} de {pageCount}
          </p>
          <nav aria-label="Paginación" className="flex items-center gap-1">
            <Button
              type="button"
              variant="outline"
              size="icon-sm"
              onClick={() => table.firstPage()}
              disabled={!table.getCanPreviousPage()}
              aria-label="Primera página"
            >
              <ChevronsLeftIcon />
            </Button>
            <Button
              type="button"
              variant="outline"
              size="icon-sm"
              onClick={() => table.previousPage()}
              disabled={!table.getCanPreviousPage()}
              aria-label="Página anterior"
            >
              <ChevronLeftIcon />
            </Button>
            <Button
              type="button"
              variant="outline"
              size="icon-sm"
              onClick={() => table.nextPage()}
              disabled={!table.getCanNextPage()}
              aria-label="Página siguiente"
            >
              <ChevronRightIcon />
            </Button>
            <Button
              type="button"
              variant="outline"
              size="icon-sm"
              onClick={() => table.lastPage()}
              disabled={!table.getCanNextPage()}
              aria-label="Última página"
            >
              <ChevronsRightIcon />
            </Button>
          </nav>
        </div>
      </div>
    </div>
  );
}
