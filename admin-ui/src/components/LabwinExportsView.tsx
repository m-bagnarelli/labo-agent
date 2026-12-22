import { useCallback, useEffect, useState } from "react";
import { CircleAlertIcon, DownloadIcon, FileTextIcon, InfoIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import {
  downloadHref,
  generatedText,
  labwinExportsApi,
  orderStatusText,
  reviewErrorText,
  type Decision,
  type ExportsOut,
  type QueuedOrder,
} from "../lib/labwinExports";
import { formatClock, formatDay } from "../lib/time";
import { ApiError } from "../lib/types";
import { OrderReview } from "./OrderReview";
import { SettingsPage } from "./SettingsLayout";
import { Alert, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Empty, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Notice = { tone: "info" | "error"; text: string };

function lostSession(err: unknown): boolean {
  return err instanceof ApiError && err.status === 403;
}

function when(iso: string): string {
  return `${formatDay(iso)} ${formatClock(iso)}`;
}

type Props = { onSessionLost: () => void };

/** The orders waiting for LabWin and the TXT files generated for them (ADR 0109). Front-desk work for every
 * operator: generate the sede's file, download it and import it in LabWin. Nothing is sent anywhere. */
export function LabwinExportsView({ onSessionLost }: Props) {
  const [data, setData] = useState<ExportsOut | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [sedeId, setSedeId] = useState<string>("");
  const [generating, setGenerating] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const next = await labwinExportsApi.list(signal);
        setData(next);
        setLoadFailed(false);
        setSedeId((current) => current || next.sedes[0]?.id || "");
      } catch (err) {
        if (isAbortError(err)) return;
        if (lostSession(err)) {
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

  const generate = async () => {
    if (!sedeId) return;
    setGenerating(true);
    setNotice(null);
    try {
      setNotice({ tone: "info", text: generatedText(await labwinExportsApi.generate(sedeId)) });
    } catch (err) {
      if (lostSession(err)) {
        onSessionLost();
        return;
      }
      setNotice({ tone: "error", text: "No se pudo generar el archivo." });
    } finally {
      setGenerating(false);
    }
    await load();
  };

  const decide = async (order: QueuedOrder, decision: Decision) => {
    setReviewing(true);
    setNotice(null);
    try {
      await labwinExportsApi.review(order, decision);
    } catch (err) {
      if (lostSession(err)) {
        onSessionLost();
        return;
      }
      setNotice({ tone: "error", text: reviewErrorText(err instanceof ApiError ? err.message : "") });
    } finally {
      setReviewing(false);
    }
    await load();
  };

  const canGenerate = Boolean(data?.configured && sedeId) && !generating;

  return (
    <SettingsPage
      title="Archivos LabWin"
      description="Las órdenes confirmadas salen en un archivo de intercambio de LabWin. Generalo, descargalo e importalo en LabWin: no se envía a ningún lado solo."
      actions={
        data && data.sedes.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {data.sedes.length > 1 ? (
              <Select value={sedeId} onValueChange={setSedeId}>
                <SelectTrigger aria-label="Sede" className="w-44">
                  <SelectValue placeholder="Sede" />
                </SelectTrigger>
                <SelectContent>
                  {data.sedes.map((sede) => (
                    <SelectItem key={sede.id} value={sede.id}>
                      {sede.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            ) : null}
            <Button onClick={() => void generate()} disabled={!canGenerate}>
              <FileTextIcon />
              {generating ? "Generando…" : "Generar archivo"}
            </Button>
          </div>
        ) : null
      }
    >
      <div aria-live="polite">
        {notice ? (
          <Alert variant={notice.tone === "error" ? "destructive" : "default"}>
            {notice.tone === "error" ? <CircleAlertIcon /> : <InfoIcon />}
            <AlertTitle>{notice.text}</AlertTitle>
          </Alert>
        ) : null}
        {data && !data.configured ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>Falta configurar la numeración de LabWin del laboratorio: todavía no se pueden generar archivos.</AlertTitle>
          </Alert>
        ) : null}
      </div>

      {loadFailed ? (
        <Alert variant="destructive">
          <CircleAlertIcon />
          <AlertTitle>No se pudieron leer los archivos.</AlertTitle>
          <Button variant="outline" size="sm" onClick={() => void load()}>
            Reintentar
          </Button>
        </Alert>
      ) : null}

      <section aria-labelledby="labwin-queued-title" className="grid gap-3">
        <h3 id="labwin-queued-title" className="font-heading text-base font-semibold">
          Órdenes esperando archivo
        </h3>
        {data === null ? (
          <Skeleton className="h-20 w-full" />
        ) : data.queued.length === 0 ? (
          <Empty>
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <FileTextIcon />
              </EmptyMedia>
              <EmptyTitle>No hay órdenes esperando.</EmptyTitle>
            </EmptyHeader>
          </Empty>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Paciente</TableHead>
                <TableHead>Sede</TableHead>
                <TableHead>Confirmada</TableHead>
                <TableHead>Estado</TableHead>
                {data.review_required ? (
                  <TableHead>
                    <span className="sr-only">Revisión</span>
                  </TableHead>
                ) : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.queued.map((order) => (
                <TableRow key={order.order_id}>
                  <TableCell>
                    <a className="underline-offset-4 hover:underline" href={`#/conversaciones/${order.conversation_id}`}>
                      {order.patient || "Sin nombre"}
                    </a>
                    {data.review_required ? (
                      <p className="text-sm whitespace-normal text-muted-foreground">
                        {[order.dni && `DNI ${order.dni}`, order.insurer, order.practices.join(", ")].filter(Boolean).join(" · ")}
                      </p>
                    ) : null}
                  </TableCell>
                  <TableCell>{order.sede}</TableCell>
                  <TableCell>{when(order.queued_at)}</TableCell>
                  <TableCell className="whitespace-normal">
                    <span className={order.review === "rejected" || order.held_reasons.length > 0 ? "text-destructive" : undefined}>
                      {orderStatusText(order, data.review_required)}
                    </span>
                  </TableCell>
                  {data.review_required ? (
                    <TableCell>
                      <OrderReview order={order} insurers={data.insurers} busy={reviewing} onDecide={decide} />
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>

      <section aria-labelledby="labwin-files-title" className="grid gap-3">
        <h3 id="labwin-files-title" className="font-heading text-base font-semibold">
          Archivos generados
        </h3>
        {data === null ? (
          <Skeleton className="h-20 w-full" />
        ) : data.files.length === 0 ? (
          <p className="text-sm text-muted-foreground">Todavía no se generó ningún archivo.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Generado</TableHead>
                <TableHead>Sede</TableHead>
                <TableHead>Órdenes</TableHead>
                <TableHead>Por</TableHead>
                <TableHead>
                  <span className="sr-only">Descargar</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.files.map((file) => (
                <TableRow key={file.id}>
                  <TableCell>{when(file.created_at)}</TableCell>
                  <TableCell>{file.sede}</TableCell>
                  <TableCell>{file.order_count}</TableCell>
                  <TableCell>{file.created_by}</TableCell>
                  <TableCell className="text-right">
                    <Button asChild variant="outline" size="sm">
                      <a href={downloadHref(file)} download={file.filename}>
                        <DownloadIcon />
                        Descargar
                      </a>
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>
    </SettingsPage>
  );
}
