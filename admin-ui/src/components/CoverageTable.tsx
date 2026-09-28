import { useMemo, useState } from "react";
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
  ChevronLeftIcon,
  ChevronRightIcon,
  ChevronsLeftIcon,
  ChevronsRightIcon,
} from "lucide-react";

import { PAGE_SIZES, type CoverageEntryOut } from "../lib/coverage";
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

const NAME_COLLATOR = new Intl.Collator("es", { sensitivity: "base" });
const CODE_COLLATOR = new Intl.Collator("es", { numeric: true });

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
      className={end ? "-mr-2.5 ml-auto h-7" : "-ml-2.5 h-7"}
      onClick={column.getToggleSortingHandler()}
    >
      {label}
      <Icon data-icon="inline-end" className={sorted ? undefined : "opacity-40"} />
    </Button>
  );
}

function columns(onOpen: (entry: CoverageEntryOut) => void): ColumnDef<CoverageEntryOut>[] {
  return [
    {
      id: "name",
      accessorFn: (entry) => entry.name,
      sortingFn: (a, b) => NAME_COLLATOR.compare(a.original.name, b.original.name),
      header: ({ column }) => <SortHeader column={column} label="Obra social" />,
      cell: ({ row }) => (
        <div className="max-w-md whitespace-normal">
          <button
            type="button"
            className="text-left font-medium underline-offset-4 hover:underline focus-visible:underline"
            onClick={(event) => {
              event.stopPropagation();
              onOpen(row.original);
            }}
          >
            {row.original.name}
          </button>
          {row.original.acronym ? <p className="text-xs text-muted-foreground">{row.original.acronym}</p> : null}
        </div>
      ),
    },
    {
      id: "labwin_code",
      // Empty codes sort last in either direction.
      accessorFn: (entry) => entry.labwin_code || undefined,
      sortUndefined: "last",
      sortingFn: (a, b) => CODE_COLLATOR.compare(a.original.labwin_code, b.original.labwin_code),
      header: ({ column }) => <SortHeader column={column} label="Código LabWin" />,
      cell: ({ row }) => {
        const entry = row.original;
        return (
          <span className="flex flex-wrap items-center gap-1.5">
            {entry.labwin_code ? <span className="font-mono">{entry.labwin_code}</span> : null}
            {entry.labwin_status === "missing" ? <Badge variant="destructive">Sin código</Badge> : null}
            {entry.labwin_status === "unknown_code" ? <Badge variant="destructive">No está en LabWin</Badge> : null}
          </span>
        );
      },
    },
    {
      id: "requires_authorization",
      enableSorting: false,
      header: "Autorización",
      cell: ({ row }) => (row.original.requires_authorization ? "Requiere" : <Muted />),
    },
    {
      id: "order_validity_days",
      accessorFn: (entry) => entry.order_validity_days ?? undefined,
      sortUndefined: "last",
      header: ({ column }) => <SortHeader column={column} label="Vigencia" end />,
      meta: { align: "end" },
      cell: ({ row }) =>
        row.original.order_validity_days !== null ? `${row.original.order_validity_days} días` : <Muted />,
    },
    {
      id: "accepts_photo_order",
      enableSorting: false,
      header: "Foto",
      cell: ({ row }) => (row.original.accepts_photo_order ? "Sí" : <Badge variant="secondary">No</Badge>),
    },
  ];
}

const ARIA_SORT = { asc: "ascending", desc: "descending" } as const;

type Props = {
  /** Already searched and filtered. */
  entries: CoverageEntryOut[];
  pagination: PaginationState;
  onPaginationChange: (next: PaginationState) => void;
  onOpen: (entry: CoverageEntryOut) => void;
};

/** The insurer list as a shadcn Data Table: sortable columns, paginated. */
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
        <TableHeader>
          {table.getHeaderGroups().map((group) => (
            <TableRow key={group.id}>
              {group.headers.map((header) => {
                const sorted = header.column.getIsSorted();
                const end = (header.column.columnDef.meta as { align?: string } | undefined)?.align === "end";
                return (
                  <TableHead
                    key={header.id}
                    aria-sort={sorted ? ARIA_SORT[sorted] : header.column.getCanSort() ? "none" : undefined}
                    className={end ? "text-right" : undefined}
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
                  const end = (cell.column.columnDef.meta as { align?: string } | undefined)?.align === "end";
                  return (
                    <TableCell key={cell.id} className={end ? "tabular text-right" : undefined}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </TableCell>
                  );
                })}
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t px-3 py-2">
        <p className="tabular text-xs text-muted-foreground">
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
