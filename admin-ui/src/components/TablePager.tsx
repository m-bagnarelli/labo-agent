import { ChevronLeftIcon, ChevronRightIcon } from "lucide-react";

import { Button } from "@/components/ui/button";

type Props = {
  /** First row shown, 1-based; 0 when nothing matches. */
  from: number;
  shown: number;
  total: number;
  pageIndex: number;
  pageCount: number;
  onPage: (index: number) => void;
};

/** The footer of a configuration table paged on the client: «1–25 de 1306», the page, previous and next. */
export function TablePager({ from, shown, total, pageIndex, pageCount, onPage }: Props) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t px-3.5 py-2">
      <p className="tabular font-mono text-xs text-muted-foreground">
        {from}–{from === 0 ? 0 : from + shown - 1} de {total}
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
          onClick={() => onPage(pageIndex - 1)}
        >
          <ChevronLeftIcon />
        </Button>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          aria-label="Página siguiente"
          disabled={pageIndex >= pageCount - 1}
          onClick={() => onPage(pageIndex + 1)}
        >
          <ChevronRightIcon />
        </Button>
      </nav>
    </div>
  );
}
