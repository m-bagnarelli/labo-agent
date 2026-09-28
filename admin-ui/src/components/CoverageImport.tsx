import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { TriangleAlertIcon, UploadIcon } from "lucide-react";

import {
  coverageApi,
  FIELD_NAMES,
  fileFormat,
  findingText,
  type ImportInfo,
  type ImportMode,
  type ImportPreview,
  type WriteResult,
} from "../lib/coverage";
import { isAbortError } from "../lib/api";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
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
import { Field, FieldDescription, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";

type Source = "file" | "sheet";

type Props = {
  /** Runs the apply; resolves null when it failed (the caller shows why). */
  onApply: (run: () => Promise<WriteResult>) => Promise<WriteResult | null>;
  /** The last apply's error, shown in the dialog. */
  error: string | null;
  highlight: boolean;
};

/** Import the list from an Excel/CSV file or a Google Sheet: preview the diff, then confirm. */
export function CoverageImport({ onApply, error, highlight }: Props) {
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
  const [info, setInfo] = useState<ImportInfo | null>(null);
  const [source, setSource] = useState<Source>("file");
  const [mode, setMode] = useState<ImportMode>("replace");
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    coverageApi
      .importInfo(controller.signal)
      .then(setInfo)
      .catch((err) => {
        if (!isAbortError(err)) setInfo(null);
      });
    return () => controller.abort();
  }, []);

  const read = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setProblem(null);
    let run: () => Promise<ImportPreview>;
    if (source === "file") {
      if (!file) return;
      const format = fileFormat(file.name);
      if (!format) {
        setProblem("Subí un Excel (.xlsx) o un CSV.");
        return;
      }
      if (info && file.size > info.max_upload_bytes) {
        setProblem("El archivo supera los 5 MB.");
        return;
      }
      run = () => coverageApi.previewFile(file, format, mode);
    } else {
      if (!url.trim()) return;
      run = () => coverageApi.previewSheet(url.trim(), mode);
    }
    setBusy(true);
    try {
      setPreview(await run());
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
        onConfirm={async (confirm) => {
          const saved = await onApply(() => coverageApi.applyImport(preview, confirm));
          if (saved) onDone();
        }}
      />
    );
  }

  return (
    <DialogContent className="sm:max-w-lg">
      <form onSubmit={(event) => void read(event)} className="grid gap-4">
        <DialogHeader>
          <DialogTitle>Importar obras sociales</DialogTitle>
          <DialogDescription>
            Antes de guardar vas a ver qué se agrega, qué cambia y qué se elimina.
          </DialogDescription>
        </DialogHeader>
        <FieldSet>
          <FieldLegend variant="label">Desde</FieldLegend>
          <RadioGroup value={source} onValueChange={(value) => setSource(value as Source)}>
            <Field orientation="horizontal">
              <RadioGroupItem value="file" id="import-source-file" />
              <FieldLabel htmlFor="import-source-file" className="font-normal">
                Un archivo Excel o CSV
              </FieldLabel>
            </Field>
            <Field orientation="horizontal">
              <RadioGroupItem value="sheet" id="import-source-sheet" />
              <FieldLabel htmlFor="import-source-sheet" className="font-normal">
                Un link de Google Sheet
              </FieldLabel>
            </Field>
          </RadioGroup>
        </FieldSet>
        {source === "file" ? (
          <Field>
            <FieldLabel htmlFor="import-file">Archivo</FieldLabel>
            <Input
              id="import-file"
              name="file"
              type="file"
              accept=".xlsx,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              required
            />
            <FieldDescription>
              Usa la primera hoja con una columna «Obra social» (o «Nombre»). Para empezar de la lista actual,
              exportala y editala.
            </FieldDescription>
          </Field>
        ) : (
          <Field>
            <FieldLabel htmlFor="import-url">Link</FieldLabel>
            <Input
              id="import-url"
              name="url"
              type="url"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder="https://docs.google.com/spreadsheets/d/…"
              autoComplete="off"
              required
            />
            <FieldDescription>
              {info?.service_account_email
                ? `Compartí la planilla como lector con ${info.service_account_email}. Se lee la pestaña del link.`
                : "La lectura de Google Sheets no está configurada en este entorno."}
            </FieldDescription>
          </Field>
        )}
        <FieldSet>
          <FieldLegend variant="label">Cómo aplicarlo</FieldLegend>
          <RadioGroup value={mode} onValueChange={(value) => setMode(value as ImportMode)}>
            <Field orientation="horizontal">
              <RadioGroupItem value="replace" id="import-mode-replace" />
              <FieldLabel htmlFor="import-mode-replace" className="font-normal">
                Reemplazar la lista: lo que no esté en el archivo se elimina
              </FieldLabel>
            </Field>
            <Field orientation="horizontal">
              <RadioGroupItem value="merge" id="import-mode-merge" />
              <FieldLabel htmlFor="import-mode-merge" className="font-normal">
                Solo agregar y actualizar: no se elimina nada
              </FieldLabel>
            </Field>
          </RadioGroup>
        </FieldSet>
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
  preview: ImportPreview;
  error: string | null;
  onBack: () => void;
  onConfirm: (confirmRemovals: number | null) => Promise<void>;
};

function PreviewStep({ preview, error, onBack, onConfirm }: PreviewProps) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const required = preview.confirm_removals_required;
  const changedNames = new Set(preview.changed.map((change) => change.name));
  const total = preview.added.length + changedNames.size + preview.removed.length;
  const anything = total > 0 || preview.reordered;
  const ready = anything && (required === null || typed.trim() === String(required));

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    try {
      await onConfirm(required);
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
            {preview.file.sheet_name ? `Hoja «${preview.file.sheet_name}», ` : ""}
            {preview.file.rows} obras sociales leídas (encabezados en la fila {preview.file.header_row}).{" "}
            {preview.mode === "replace" ? "Reemplaza la lista." : "Solo agrega y actualiza."}
          </DialogDescription>
        </DialogHeader>
        <div className="grid max-h-[60vh] gap-4 overflow-y-auto pr-1">
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Nuevas" value={preview.added.length} />
            <Stat label="Cambian" value={changedNames.size} />
            <Stat label="Se eliminan" value={preview.removed.length} tone={preview.removed.length ? "bad" : undefined} />
            <Stat label="Sin cambios" value={preview.unchanged} />
          </dl>
          {preview.reordered ? (
            <Alert>
              <AlertTitle>Cambia el orden de la lista</AlertTitle>
              <AlertDescription>La tabla y el Excel exportado van a seguir el orden del archivo.</AlertDescription>
            </Alert>
          ) : null}
          {preview.file.columns_missing.length > 0 ? (
            <Alert>
              <AlertTitle>El archivo no tiene estas columnas</AlertTitle>
              <AlertDescription>
                {preview.file.columns_missing.map((field) => FIELD_NAMES[field] ?? field).join(", ")}: cada obra
                social conserva lo que tenía (las nuevas quedan vacías).
              </AlertDescription>
            </Alert>
          ) : null}
          {preview.removed.length > 0 ? (
            <Section title="Se eliminan" hint="El bot va a responder que el laboratorio no trabaja con ellas.">
              <p className="text-sm">{preview.removed.join(", ")}</p>
            </Section>
          ) : null}
          {preview.added.length > 0 ? (
            <Section title="Nuevas">
              <p className="text-sm">{preview.added.join(", ")}</p>
            </Section>
          ) : null}
          {preview.changed.length > 0 ? (
            <Section title="Cambian">
              <ul className="grid gap-1.5 text-sm">
                {preview.changed.map((change) => (
                  <li key={`${change.name}-${change.field}`}>
                    <span className="font-medium">{change.name}</span>{" "}
                    <Badge variant="secondary">{change.label}</Badge>
                    <p className="text-muted-foreground">
                      <del className="decoration-destructive/60">{change.before || "vacío"}</del>
                      {" → "}
                      <ins className="no-underline text-foreground">{change.after || "vacío"}</ins>
                    </p>
                  </li>
                ))}
              </ul>
            </Section>
          ) : null}
          {preview.findings.length > 0 ? (
            <Section title="Para revisar">
              <ul className="list-disc pl-5 text-sm">
                {preview.findings.map((finding) => (
                  <li key={`${finding.code}-${finding.name}-${finding.message}`}>{findingText(finding)}</li>
                ))}
              </ul>
            </Section>
          ) : null}
          {preview.issues.length > 0 ? (
            <Section title="Celdas que no se entendieron">
              <ul className="list-disc pl-5 text-sm">
                {preview.issues.map((issue) => (
                  <li key={`${issue.row}-${issue.message}`}>
                    Fila {issue.row}
                    {issue.name ? ` (${issue.name})` : ""}: {issue.message}
                  </li>
                ))}
              </ul>
            </Section>
          ) : null}
        </div>
        {required !== null ? (
          <Field>
            <FieldLabel htmlFor="import-confirm">Escribí {required} para confirmar las eliminaciones</FieldLabel>
            <Input
              id="import-confirm"
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
              inputMode="numeric"
              autoComplete="off"
              required
              className="max-w-32"
            />
          </Field>
        ) : null}
        {error ? (
          <Alert variant="destructive" aria-live="polite">
            <TriangleAlertIcon />
            <AlertTitle>{error}</AlertTitle>
          </Alert>
        ) : null}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onBack}>
            Volver
          </Button>
          <Button type="submit" disabled={!ready || busy}>
            {!anything
              ? "No hay cambios"
              : total === 0
                ? "Aplicar el orden nuevo"
                : `Importar ${total} ${total === 1 ? "cambio" : "cambios"}`}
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

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="grid gap-1">
      <h3 className="text-sm font-medium">{title}</h3>
      {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
      {children}
    </section>
  );
}
