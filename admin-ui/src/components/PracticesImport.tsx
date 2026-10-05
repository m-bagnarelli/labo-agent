import { useState, type FormEvent, type ReactNode } from "react";
import { TriangleAlertIcon, UploadIcon } from "lucide-react";

import { fileFormat } from "../lib/coverage";
import { practicesApi, type CatalogApplied, type CatalogPreview, type PracticeRef } from "../lib/practices";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";

const MAX_BYTES = 5 * 1024 * 1024;
// Names listed per section in the preview; the counts above are complete.
const MAX_LISTED = 60;

type Props = {
  /** Runs the apply; resolves null when it failed (the caller shows why). */
  onApply: (run: () => Promise<CatalogApplied>) => Promise<CatalogApplied | null>;
  /** The last apply's error, shown in the dialog. */
  error: string | null;
  highlight: boolean;
};

/** Replace the catalog with LabWin's nomenclator export: preview the diff, then confirm. */
export function PracticesImport({ onApply, error, highlight }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button type="button" variant={highlight ? "default" : "outline"} size="sm">
          <UploadIcon data-icon="inline-start" />
          Importar
        </Button>
      </DialogTrigger>
      {open ? <ImportFlow error={error} onApply={onApply} onDone={() => setOpen(false)} /> : null}
    </Dialog>
  );
}

function ImportFlow({ error, onApply, onDone }: Omit<Props, "highlight"> & { onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<CatalogPreview | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const read = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setProblem(null);
    if (!file) return;
    const format = fileFormat(file.name);
    if (!format) {
      setProblem("Subí un CSV o un Excel (.xlsx).");
      return;
    }
    if (file.size > MAX_BYTES) {
      setProblem("El archivo supera los 5 MB.");
      return;
    }
    setBusy(true);
    try {
      setPreview(await practicesApi.previewFile(file, format));
    } catch (err) {
      setProblem(err instanceof ApiError ? err.detail : "No se pudo leer. Intentá de nuevo.");
    } finally {
      setBusy(false);
    }
  };

  if (preview) {
    return (
      <PreviewStep
        preview={preview}
        error={error}
        onBack={() => setPreview(null)}
        onConfirm={async () => {
          const saved = await onApply(() => practicesApi.applyImport(preview));
          if (saved) onDone();
        }}
      />
    );
  }

  return (
    <DialogContent className="sm:max-w-lg">
      <form onSubmit={(event) => void read(event)} className="grid gap-4">
        <DialogHeader>
          <DialogTitle>Importar prácticas</DialogTitle>
          <DialogDescription>
            El archivo reemplaza la lista entera. Antes de guardar vas a ver qué se agrega, qué cambia y qué se
            elimina.
          </DialogDescription>
        </DialogHeader>
        <Field>
          <FieldLabel htmlFor="practices-file">Archivo</FieldLabel>
          <Input
            id="practices-file"
            name="file"
            type="file"
            accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            required
          />
          <FieldDescription>
            El «Listado de Nomenclador base» de LabWin: columnas «Abreviación», «Denominación», «Días de
            realización» y «Días para finalización». Lo marcado «NO USAR» se deja afuera.
          </FieldDescription>
        </Field>
        {problem ? (
          <Alert variant="destructive" aria-live="polite">
            <TriangleAlertIcon />
            <AlertTitle>{problem}</AlertTitle>
          </Alert>
        ) : null}
        <DialogFooter>
          <Button type="submit" disabled={busy}>
            {busy ? "Leyendo…" : "Ver cambios"}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}

type PreviewProps = {
  preview: CatalogPreview;
  error: string | null;
  onBack: () => void;
  onConfirm: () => Promise<void>;
};

function PreviewStep({ preview, error, onBack, onConfirm }: PreviewProps) {
  const [busy, setBusy] = useState(false);
  const total = preview.added.length + preview.changed.length + preview.removed.length;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (total === 0) return;
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
    }
  };

  return (
    <DialogContent className="sm:max-w-3xl">
      <form onSubmit={(event) => void submit(event)} className="grid min-h-0 gap-4">
        <DialogHeader>
          <DialogTitle>Revisá los cambios</DialogTitle>
          <DialogDescription>
            {preview.rows} prácticas leídas (encabezados en la fila {preview.header_row + 1}).
            {preview.retired > 0 ? ` ${preview.retired} marcadas «NO USAR» quedan afuera.` : ""}
          </DialogDescription>
        </DialogHeader>
        <div className="grid max-h-[60vh] gap-4 overflow-y-auto pr-1">
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Nuevas" value={preview.added.length} />
            <Stat label="Cambian" value={preview.changed.length} />
            <Stat label="Se eliminan" value={preview.removed.length} tone={preview.removed.length ? "bad" : undefined} />
            <Stat label="Sin cambios" value={preview.unchanged} />
          </dl>
          {preview.removed.length > 0 ? (
            <Section title="Se eliminan" refs={preview.removed} />
          ) : null}
          {preview.added.length > 0 ? <Section title="Nuevas" refs={preview.added} /> : null}
          {preview.changed.length > 0 ? <Section title="Cambian" refs={preview.changed} /> : null}
          {preview.issues.length > 0 ? (
            <section className="grid gap-1">
              <h3 className="text-sm font-medium">Celdas que no se entendieron</h3>
              <ul className="list-disc pl-5 text-sm">
                {preview.issues.map((issue) => (
                  <li key={`${issue.row}-${issue.message}`}>
                    Fila {issue.row}
                    {issue.name ? ` (${issue.name})` : ""}: {issue.message}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
        {error ? (
          <Alert variant="destructive" aria-live="polite">
            <TriangleAlertIcon />
            <AlertTitle>{error}</AlertTitle>
          </Alert>
        ) : null}
        {total > 0 && preview.removed.length > 0 ? (
          <Alert>
            <TriangleAlertIcon />
            <AlertTitle>Las que no están en el archivo se eliminan</AlertTitle>
            <AlertDescription>El bot deja de saber qué días se hacen y cuánto tardan.</AlertDescription>
          </Alert>
        ) : null}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onBack}>
            Volver
          </Button>
          <Button type="submit" disabled={total === 0 || busy}>
            {total === 0 ? "No hay cambios" : `Importar ${total} ${total === 1 ? "cambio" : "cambios"}`}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: "bad" }) {
  return (
    <div className="rounded-lg border bg-card px-3 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className={tone === "bad" ? "tabular text-lg font-semibold text-destructive" : "tabular text-lg font-semibold"}>
        {value}
      </dd>
    </div>
  );
}

function Section({ title, refs }: { title: string; refs: PracticeRef[] }): ReactNode {
  const listed = refs.slice(0, MAX_LISTED);
  return (
    <section className="grid gap-1">
      <h3 className="text-sm font-medium">{title}</h3>
      <p className="text-sm">
        {listed.map((ref) => `${ref.nombre} (${ref.abrev})`).join(", ")}
        {refs.length > listed.length ? ` y ${refs.length - listed.length} más.` : ""}
      </p>
    </section>
  );
}
