import { useCallback, useEffect, useState, type FormEvent } from "react";
import { CopyIcon, InfoIcon, SearchIcon, Trash2Icon, TriangleAlertIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { mockNomenApi, type MockNomen, type Practice } from "../lib/mockNomen";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const WHEN = new Intl.DateTimeFormat("es-AR", { dateStyle: "short", timeStyle: "short" });

const EMPTY: Practice = { abrev: "", nombre: "", codigo: "", precio: "" };

function fold(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

type Notice = { tone: "ok" | "error"; text: string };

type Props = { onSessionLost: () => void };

/** Practices the staging bot recognizes as if the mock LabWin had them (ADR 0069). */
export function MockNomenConfig({ onSessionLost }: Props) {
  const [data, setData] = useState<MockNomen | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [draft, setDraft] = useState<Practice>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [query, setQuery] = useState("");

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await mockNomenApi.list(signal));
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
    if (err instanceof ApiError && err.code === "duplicate_name") {
      const existing = typeof err.data?.existing === "string" ? err.data.existing : null;
      setNotice({
        tone: "error",
        text: existing
          ? `Ya está ${existing}: el bot lo entiende como el mismo nombre.`
          : "Ya hay una práctica con ese nombre.",
      });
      return;
    }
    setNotice({ tone: "error", text: fallback });
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setNotice(null);
    try {
      const added = await mockNomenApi.add(draft);
      setDraft(EMPTY);
      setNotice({ tone: "ok", text: `Agregué ${added.nombre}. El bot ya la reconoce.` });
      await load();
    } catch (err) {
      failed(err, "No se pudo agregar. Intentá de nuevo.");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string, nombre: string) => {
    setBusy(true);
    setNotice(null);
    try {
      await mockNomenApi.remove(id);
      setNotice({ tone: "ok", text: `Eliminé ${nombre}.` });
      await load();
    } catch (err) {
      failed(err, "No se pudo eliminar. Intentá de nuevo.");
    } finally {
      setBusy(false);
    }
  };

  const copy = (practice: Practice) => {
    setNotice(null);
    setDraft({ ...practice, nombre: "" });
    document.getElementById("practice-nombre")?.focus();
  };

  const set = (field: keyof Practice, value: string) => setDraft((current) => ({ ...current, [field]: value }));

  const canEdit = Boolean(data?.can_edit);
  const needle = fold(query.trim());
  const nomen = (data?.nomen ?? []).filter(
    (row) => !needle || fold(`${row.abrev} ${row.nombre} ${row.codigo}`).includes(needle),
  );

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-7xl grid-cols-[minmax(0,1fr)] gap-4 px-4 py-6 sm:px-6">
        <header className="grid gap-1">
          <h2 className="font-heading text-xl font-semibold tracking-tight">Prácticas del LabWin de prueba</h2>
          <p className="text-sm text-muted-foreground">
            Solo en staging. El bot reconoce estas prácticas como si estuvieran en el LabWin de prueba; nunca se
            escriben en el LabWin del laboratorio.
          </p>
        </header>

        <div className="grid gap-2" aria-live="polite">
          {notice ? (
            <Alert variant={notice.tone === "error" ? "destructive" : "default"}>
              {notice.tone === "error" ? <TriangleAlertIcon /> : <InfoIcon />}
              <AlertTitle>{notice.text}</AlertTitle>
            </Alert>
          ) : null}
          {data && !canEdit ? (
            <Alert>
              <InfoIcon />
              <AlertTitle>Solo lectura</AlertTitle>
              <AlertDescription>Las prácticas las agrega un admin del laboratorio.</AlertDescription>
            </Alert>
          ) : null}
        </div>

        {loadFailed ? <p className="text-sm text-destructive">No se pudo cargar el nomenclador.</p> : null}
        {data === null && !loadFailed ? (
          <div className="grid gap-2">
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
          </div>
        ) : null}

        {data && canEdit ? (
          <Card>
            <CardHeader>
              <CardTitle>Agregar práctica</CardTitle>
              <CardDescription>
                Para un sinónimo («plaquetas» → hemograma) tocá «Copiar» en la práctica de abajo y escribí solo el
                nombre nuevo.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form method="post" onSubmit={submit}>
                <FieldGroup className="grid gap-4 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
                  <Field>
                    <FieldLabel htmlFor="practice-nombre">Nombre</FieldLabel>
                    <Input
                      id="practice-nombre"
                      name="nombre"
                      required
                      maxLength={255}
                      autoComplete="off"
                      value={draft.nombre}
                      onChange={(event) => set("nombre", event.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="practice-abrev">Abreviatura</FieldLabel>
                    <Input
                      id="practice-abrev"
                      name="abrev"
                      required
                      maxLength={16}
                      autoComplete="off"
                      className="font-mono uppercase"
                      value={draft.abrev}
                      onChange={(event) => set("abrev", event.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="practice-codigo">Código</FieldLabel>
                    <Input
                      id="practice-codigo"
                      name="codigo"
                      maxLength={32}
                      inputMode="numeric"
                      autoComplete="off"
                      className="font-mono"
                      value={draft.codigo}
                      onChange={(event) => set("codigo", event.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="practice-precio">Precio</FieldLabel>
                    <Input
                      id="practice-precio"
                      name="precio"
                      maxLength={32}
                      inputMode="decimal"
                      autoComplete="off"
                      className="font-mono"
                      value={draft.precio}
                      onChange={(event) => set("precio", event.target.value)}
                    />
                  </Field>
                  <Button type="submit" disabled={busy}>
                    Agregar
                  </Button>
                </FieldGroup>
              </form>
            </CardContent>
          </Card>
        ) : null}

        {data ? (
          <section className="grid gap-2" aria-labelledby="added-title">
            <h3 id="added-title" className="font-heading text-base font-semibold">
              Agregadas desde el panel
            </h3>
            {data.added.length === 0 ? (
              <p className="text-sm text-muted-foreground">Todavía no se agregó ninguna.</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Nombre</TableHead>
                    <TableHead>Abrev.</TableHead>
                    <TableHead>Código</TableHead>
                    <TableHead>Precio</TableHead>
                    <TableHead>Agregó</TableHead>
                    {canEdit ? <TableHead className="w-0" /> : null}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.added.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell>{row.nombre}</TableCell>
                      <TableCell className="font-mono">{row.abrev}</TableCell>
                      <TableCell className="font-mono">{row.codigo}</TableCell>
                      <TableCell className="tabular font-mono">{row.precio}</TableCell>
                      <TableCell className="text-muted-foreground">
                        {row.operator ?? "—"} ·{" "}
                        <time dateTime={row.created_at}>{WHEN.format(new Date(row.created_at))}</time>
                      </TableCell>
                      {canEdit ? (
                        <TableCell>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            disabled={busy}
                            aria-label={`Eliminar ${row.nombre}`}
                            onClick={() => void remove(row.id, row.nombre)}
                          >
                            <Trash2Icon />
                          </Button>
                        </TableCell>
                      ) : null}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </section>
        ) : null}

        {data ? (
          <section className="grid gap-2" aria-labelledby="nomen-title">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <h3 id="nomen-title" className="font-heading text-base font-semibold">
                Nomenclador del LabWin de prueba
              </h3>
              <Field className="w-full max-w-sm">
                <FieldLabel htmlFor="nomen-search" className="sr-only">
                  Buscar
                </FieldLabel>
                <InputGroup>
                  <InputGroupInput
                    id="nomen-search"
                    type="search"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="Nombre, abreviatura o código"
                    autoComplete="off"
                  />
                  <InputGroupAddon align="inline-start">
                    <SearchIcon />
                  </InputGroupAddon>
                </InputGroup>
              </Field>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Nombre</TableHead>
                  <TableHead>Abrev.</TableHead>
                  <TableHead>Código</TableHead>
                  <TableHead>Precio</TableHead>
                  {canEdit ? <TableHead className="w-0" /> : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {nomen.map((row, index) => (
                  <TableRow key={`${row.abrev}-${row.nombre}-${index}`}>
                    <TableCell>{row.nombre}</TableCell>
                    <TableCell className="font-mono">{row.abrev}</TableCell>
                    <TableCell className="font-mono">{row.codigo}</TableCell>
                    <TableCell className="tabular font-mono">{row.precio}</TableCell>
                    {canEdit ? (
                      <TableCell>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          aria-label={`Copiar ${row.nombre}`}
                          onClick={() => copy(row)}
                        >
                          <CopyIcon data-icon="inline-start" />
                          Copiar
                        </Button>
                      </TableCell>
                    ) : null}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </section>
        ) : null}
      </div>
    </main>
  );
}
