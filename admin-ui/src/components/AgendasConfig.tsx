import { useCallback, useEffect, useState } from "react";
import { EllipsisIcon, EyeIcon, InfoIcon, PencilIcon, PlusIcon, Trash2Icon, TriangleAlertIcon } from "lucide-react";

import {
  agendaErrorMessage,
  agendasApi,
  bandsSummary,
  hoursSummary,
  KIND_LABELS,
  mapsHref,
  type AgendaIn,
  type AgendaList,
  type AgendaOut,
} from "../lib/agendas";
import { isAbortError } from "../lib/api";
import { coverageApi } from "../lib/coverage";
import { announceConfigChange } from "../lib/settings";
import { ApiError } from "../lib/types";
import { AgendaEditor, type Insurer } from "./AgendaEditor";
import { SettingsPage } from "./SettingsLayout";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Notice = { tone: "ok" | "error"; text: string };

type Props = { onSessionLost: () => void };

/** The laboratory's agendas: when the bot offers slots and, for home visits, where they go and what they cost (ADR 0107). */
export function AgendasConfig({ onSessionLost }: Props) {
  const [data, setData] = useState<AgendaList | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [insurers, setInsurers] = useState<Insurer[] | null>(null);
  const [insurersFailed, setInsurersFailed] = useState(false);
  const [editing, setEditing] = useState<{ agenda: AgendaOut | null } | null>(null);
  const [deleting, setDeleting] = useState<AgendaOut | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setData(await agendasApi.list(signal));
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
    // The coverage list feeds «Obras sociales sin cargo»; a failure keeps the agenda's own picks.
    coverageApi.list(controller.signal).then(
      (list) => setInsurers(list.entries.map((entry) => ({ key: entry.key, name: entry.name }))),
      (err: unknown) => {
        if (!isAbortError(err)) setInsurersFailed(true);
      },
    );
    return () => controller.abort();
  }, [load]);

  const canEdit = data?.can_edit ?? false;
  const agendas = data?.agendas ?? [];

  const open = (agenda: AgendaOut | null) => {
    setNotice(null);
    setSaveError(null);
    setEditing({ agenda });
  };

  const save = async (body: AgendaIn): Promise<boolean> => {
    const current = editing?.agenda ?? null;
    try {
      const saved = current ? await agendasApi.update(current.id, body) : await agendasApi.create(body);
      setNotice({ tone: "ok", text: current ? `Guardé ${saved.name}.` : `Creé ${saved.name}.` });
      announceConfigChange();
      await load();
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        onSessionLost();
        return false;
      }
      if (err instanceof ApiError && err.status === 422)
        setSaveError(agendaErrorMessage(err.code) ?? "Revisá los datos marcados.");
      else
        setSaveError(
          (err instanceof ApiError ? agendaErrorMessage(err.code) : null) ?? "No se pudo guardar. Intentá de nuevo.",
        );
      return false;
    }
  };

  const remove = async (agenda: AgendaOut) => {
    setDeleting(null);
    try {
      await agendasApi.remove(agenda.id);
      setNotice({ tone: "ok", text: `Eliminé ${agenda.name}.` });
      announceConfigChange();
      await load();
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        onSessionLost();
        return;
      }
      setNotice({
        tone: "error",
        text: (err instanceof ApiError ? agendaErrorMessage(err.code) : null) ?? "No se pudo eliminar. Intentá de nuevo.",
      });
    }
  };

  return (
    <SettingsPage
      title="Agendas"
      description="Cuándo ofrece turnos el bot. Una agenda de domicilios dice además desde dónde salen las visitas y cuánto cuestan según la distancia."
      actions={
        canEdit ? (
          <Button type="button" size="sm" onClick={() => open(null)}>
            <PlusIcon data-icon="inline-start" />
            Nueva agenda
          </Button>
        ) : null
      }
    >
      <div className="grid gap-2" aria-live="polite">
        {notice ? (
          <Alert variant={notice.tone === "error" ? "destructive" : "default"}>
            {notice.tone === "error" ? <TriangleAlertIcon /> : <InfoIcon />}
            <AlertTitle>{notice.text}</AlertTitle>
          </Alert>
        ) : null}
        {data && agendas.length > 0 && !canEdit ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>Solo lectura</AlertTitle>
            <AlertDescription>Las agendas las cambia un admin del laboratorio.</AlertDescription>
          </Alert>
        ) : null}
        {data && agendas.length === 0 ? (
          <Alert>
            <InfoIcon />
            <AlertTitle>Todavía no hay agendas</AlertTitle>
            <AlertDescription>
              Mientras tanto, el bot no ofrece turnos ni extracciones a domicilio.
              {canEdit ? " Creá una con «Nueva agenda»." : null}
            </AlertDescription>
          </Alert>
        ) : null}
      </div>

      {loadFailed ? <p className="text-sm text-destructive">No se pudieron cargar las agendas.</p> : null}
      {data === null && !loadFailed ? (
        <div className="grid gap-2">
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
      ) : null}

      {agendas.length > 0 ? (
        <div className="rounded-lg border bg-card">
          <Table>
            <TableHeader className="bg-muted/40">
              <TableRow>
                <TableHead className="px-3.5 text-xs text-muted-foreground">Agenda</TableHead>
                <TableHead className="px-3.5 text-xs text-muted-foreground">Disponibilidad</TableHead>
                <TableHead className="px-3.5 text-xs text-muted-foreground">Domicilio</TableHead>
                <TableHead className="w-12">
                  <span className="sr-only">Acciones</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {agendas.map((agenda) => (
                <AgendaRow
                  key={agenda.id}
                  agenda={agenda}
                  canEdit={canEdit}
                  onOpen={() => open(agenda)}
                  onDelete={() => {
                    setNotice(null);
                    setDeleting(agenda);
                  }}
                />
              ))}
            </TableBody>
          </Table>
        </div>
      ) : null}

      <AgendaEditor
        agenda={editing?.agenda ?? null}
        open={editing !== null}
        canEdit={canEdit}
        defaultActive={!agendas.some((agenda) => agenda.active)}
        insurers={insurers}
        insurersFailed={insurersFailed}
        sedes={data?.sedes ?? []}
        error={saveError}
        onOpenChange={(next) => {
          if (!next) setEditing(null);
        }}
        onSave={save}
        onSessionLost={onSessionLost}
      />

      {/* Controlled, outside the row menu: a dialog opened from inside a menu keeps the page inert. */}
      <AlertDialog open={deleting !== null} onOpenChange={(next) => !next && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Eliminar {deleting?.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              El bot deja de ofrecer sus turnos. Si la agenda ya tiene reservas no se puede eliminar: desactivala.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => deleting && void remove(deleting)}>
              Eliminar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsPage>
  );
}

type RowProps = { agenda: AgendaOut; canEdit: boolean; onOpen: () => void; onDelete: () => void };

function AgendaRow({ agenda, canEdit, onOpen, onDelete }: RowProps) {
  const home = agenda.home_visit;
  const gone = home?.exempt_insurers.filter((insurer) => insurer.name === null).length ?? 0;
  const exempt = home?.exempt_insurers.flatMap((insurer) => (insurer.name ? [insurer.name] : [])) ?? [];

  return (
    <TableRow>
      <TableCell className="px-3.5 align-top whitespace-normal">
        <div className="grid gap-1">
          <span className="font-medium">{agenda.name}</span>
          <span className="flex flex-wrap gap-1">
            <Badge variant="outline">{KIND_LABELS[agenda.kind]}</Badge>
            {agenda.active ? <Badge variant="ok">Activa</Badge> : <Badge variant="secondary">Inactiva</Badge>}
          </span>
        </div>
      </TableCell>
      <TableCell className="px-3.5 align-top text-sm whitespace-normal">
        <div className="grid gap-0.5">
          <span>{hoursSummary(agenda.hours)}</span>
          <span className="text-xs text-muted-foreground">
            Turnos de {agenda.slot_minutes} min · preaviso {agenda.notice_days}{" "}
            {agenda.notice_days === 1 ? "día" : "días"} · ventana {agenda.window_days}{" "}
            {agenda.window_days === 1 ? "día" : "días"}
          </span>
        </div>
      </TableCell>
      <TableCell className="px-3.5 align-top text-sm whitespace-normal">
        {home ? (
          <div className="grid gap-0.5">
            {home.origin ? (
              <a
                href={mapsHref(home.origin)}
                target="_blank"
                rel="noopener noreferrer"
                className="text-primary underline-offset-4 hover:underline"
              >
                Sale de {home.origin.normalized}
                <span className="sr-only"> (mapa, se abre en otra pestaña)</span>
              </a>
            ) : (
              <span className="text-destructive">Sin dirección de salida</span>
            )}
            <span className="text-xs text-muted-foreground">{bandsSummary(home.bands)}</span>
            {exempt.length > 0 ? (
              <span className="text-xs text-muted-foreground">Sin cargo: {exempt.join(", ")}</span>
            ) : null}
            {(home.insurer_scheduled ?? []).length > 0 ? (
              <span className="text-xs text-muted-foreground">
                Lo agenda la cobertura: {(home.insurer_scheduled ?? []).map((row) => row.name ?? row.key).join(", ")}
              </span>
            ) : null}
            {gone > 0 ? (
              <span className="flex items-center gap-1 text-xs text-destructive">
                <TriangleAlertIcon className="size-3.5" aria-hidden="true" />
                {gone === 1
                  ? "1 obra social sin cargo ya no está en Obras sociales"
                  : `${gone} obras sociales sin cargo ya no están en Obras sociales`}
              </span>
            ) : null}
          </div>
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </TableCell>
      <TableCell className="py-1 align-top">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="ghost" size="icon-sm" aria-label={`Acciones para ${agenda.name}`}>
              <EllipsisIcon />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-44">
            <DropdownMenuItem onSelect={onOpen}>
              {canEdit ? <PencilIcon /> : <EyeIcon />}
              {canEdit ? "Editar" : "Ver"}
            </DropdownMenuItem>
            {canEdit ? (
              <DropdownMenuItem variant="destructive" onSelect={onDelete}>
                <Trash2Icon />
                Eliminar
              </DropdownMenuItem>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      </TableCell>
    </TableRow>
  );
}
