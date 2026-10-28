import { useState, type FormEvent, type KeyboardEvent } from "react";
import { ExternalLinkIcon, MapPinIcon, PlusIcon, TriangleAlertIcon, XIcon } from "lucide-react";

import {
  agendaErrorMessage,
  agendasApi,
  amountOf,
  hhmm,
  kmOf,
  kmText,
  LIMITS,
  mapsHref,
  WEEKDAY_NAMES,
  wholeOf,
  type AgendaIn,
  type AgendaOut,
  type LocateResult,
  type Place,
  type SedeRef,
} from "../lib/agendas";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSeparator,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";

type HoursDraft = { id: string; weekday: string; first: string; last: string; places: string };
type BandDraft = { id: string; km: string; amount: string };

type Draft = {
  name: string;
  active: boolean;
  slot_minutes: string;
  notice_days: string;
  window_days: string;
  patient_text: string;
  hours: HoursDraft[];
  origin: Place | null;
  sede_id: string;
  bands: BandDraft[];
  exempt: string[];
  scheduled: ScheduledDraft[];
};

type ScheduledDraft = { id: string; key: string; text: string };

/** A coverage entry the admin can mark as paying nothing: `key` is the backend's normalize(name). */
export type Insurer = { key: string; name: string };

function toDraft(agenda: AgendaOut | null, defaultActive: boolean, sedes: SedeRef[]): Draft {
  const home = agenda?.home_visit ?? null;
  return {
    name: agenda?.name ?? "",
    active: agenda?.active ?? defaultActive,
    slot_minutes: String(agenda?.slot_minutes ?? 60),
    notice_days: String(agenda?.notice_days ?? 1),
    window_days: String(agenda?.window_days ?? 30),
    patient_text: agenda?.patient_text ?? "",
    hours: (agenda?.hours ?? []).map((row) => ({
      id: crypto.randomUUID(),
      weekday: String(row.weekday),
      first: hhmm(row.first),
      last: hhmm(row.last),
      places: row.places?.toString() ?? "",
    })),
    origin: home?.origin ?? null,
    // With one sede there is nothing to pick: the backend takes it.
    sede_id: home?.sede_id || (sedes.length === 1 ? (sedes[0]?.id ?? "") : ""),
    bands: (home?.bands ?? []).map((band) => ({
      id: crypto.randomUUID(),
      km: String(band.up_to_km),
      amount: String(band.amount),
    })),
    exempt: (home?.exempt_insurers ?? []).map((insurer) => insurer.key),
    scheduled: (home?.insurer_scheduled ?? []).map((row) => ({ id: crypto.randomUUID(), key: row.key, text: row.text })),
  };
}

const isBlankBand = (band: BandDraft) => !band.km.trim() && !band.amount.trim();

function inRange(text: string, [min, max]: readonly [number, number]): boolean {
  const value = wholeOf(text);
  return value >= min && value <= max;
}

/** What is wrong with the draft, by field; empty when it can be sent. */
function validate(draft: Draft, sedes: SedeRef[]): Record<string, string> {
  const errors: Record<string, string> = {};
  const name = draft.name.trim();
  if (!name || name.length > LIMITS.name) errors.name = `Escribí un nombre de hasta ${LIMITS.name} caracteres.`;
  if (!inRange(draft.slot_minutes, LIMITS.slotMinutes)) errors.slot = "Entre 5 y 720 minutos.";
  if (!inRange(draft.notice_days, LIMITS.noticeDays)) errors.notice = "Entre 0 y 60 días.";
  if (!inRange(draft.window_days, LIMITS.windowDays)) errors.window = "Entre 1 y 365 días.";
  if (draft.patient_text.length > LIMITS.patientText) errors.text = `Hasta ${LIMITS.patientText} caracteres.`;
  for (const row of draft.hours) {
    const places = row.places.trim();
    if (!row.first || !row.last) errors[`hour-${row.id}`] = "Completá el primer y el último turno.";
    else if (hhmm(row.last) < hhmm(row.first)) errors[`hour-${row.id}`] = "El último turno no puede ser antes del primero.";
    else if (places && !(wholeOf(places) >= 1 && wholeOf(places) <= LIMITS.places))
      errors[`hour-${row.id}`] = "Los lugares son un número desde 1, o vacío para no tener límite.";
  }
  let previous = 0;
  for (const band of draft.bands.filter((band) => !isBlankBand(band))) {
    const km = kmOf(band.km);
    const amount = amountOf(band.amount);
    if (!(km > 0 && km <= LIMITS.bandKm)) errors[`band-${band.id}`] = "Los km son un número mayor que 0, hasta 500.";
    else if (km <= previous) errors[`band-${band.id}`] = "Cada tramo tiene que llegar más lejos que el anterior.";
    else if (!(amount >= 0 && amount <= LIMITS.bandAmount))
      errors[`band-${band.id}`] = "El precio es un monto en pesos, sin centavos.";
    if (km > 0) previous = Math.max(previous, km);
  }
  if (sedes.length > 1 && !sedes.some((sede) => sede.id === draft.sede_id))
    errors.sede = "Elegí la sede de las visitas.";
  if (draft.exempt.length > LIMITS.exempt) errors.exempt = `Hasta ${LIMITS.exempt} obras sociales.`;
  const seen = new Set<string>();
  for (const row of draft.scheduled) {
    const text = row.text.trim();
    if (!row.key) errors[`scheduled-${row.id}`] = "Elegí la obra social.";
    else if (seen.has(row.key)) errors[`scheduled-${row.id}`] = "Esa obra social ya está en la lista.";
    else if (!text || text.length > LIMITS.scheduledText)
      errors[`scheduled-${row.id}`] = `Escribí cómo lo pide, hasta ${LIMITS.scheduledText} caracteres.`;
    seen.add(row.key);
  }
  return errors;
}

function fromDraft(draft: Draft): AgendaIn {
  return {
    name: draft.name.trim(),
    kind: "home_visit",
    active: draft.active,
    slot_minutes: wholeOf(draft.slot_minutes),
    notice_days: wholeOf(draft.notice_days),
    window_days: wholeOf(draft.window_days),
    patient_text: draft.patient_text.trim(),
    hours: draft.hours.map((row) => ({
      weekday: Number(row.weekday),
      first: hhmm(row.first),
      last: hhmm(row.last),
      places: row.places.trim() ? wholeOf(row.places) : null,
    })),
    home_visit: {
      origin: draft.origin,
      sede_id: draft.sede_id,
      bands: draft.bands
        .filter((band) => !isBlankBand(band))
        .map((band) => ({ up_to_km: kmOf(band.km), amount: amountOf(band.amount) })),
      exempt_insurers: draft.exempt,
      insurer_scheduled: draft.scheduled.map((row) => ({ key: row.key, text: row.text.trim() })),
    },
  };
}

type Props = {
  /** The agenda being edited; null for a new one. */
  agenda: AgendaOut | null;
  open: boolean;
  canEdit: boolean;
  /** «Activa» for a new agenda: only when the laboratory has no active one yet. */
  defaultActive: boolean;
  /** The laboratory's coverage list; null while loading or when it failed. */
  insurers: Insurer[] | null;
  insurersFailed: boolean;
  /** The laboratory's sedes: a home visit belongs to one. */
  sedes: SedeRef[];
  /** Why the last save failed, shown in the sheet (the page is behind it). */
  error: string | null;
  onOpenChange: (open: boolean) => void;
  /** Runs the write; resolves false when it failed (the caller sets `error`). */
  onSave: (agenda: AgendaIn) => Promise<boolean>;
  onSessionLost: () => void;
};

/** Create or edit one agenda: when it offers slots and, for home visits, where it goes and what it charges. */
export function AgendaEditor(props: Props) {
  // Remount per agenda so the draft starts from that agenda.
  return <EditorSheet key={props.open ? (props.agenda?.id ?? "__new__") : "__closed__"} {...props} />;
}

function EditorSheet({
  agenda,
  open,
  canEdit,
  defaultActive,
  insurers,
  insurersFailed,
  sedes,
  error,
  onOpenChange,
  onSave,
  onSessionLost,
}: Props) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(agenda, defaultActive, sedes));
  const [showErrors, setShowErrors] = useState(false);
  const [busy, setBusy] = useState(false);
  const readOnly = !canEdit;
  const errors = showErrors ? validate(draft, sedes) : {};
  const invalid = Object.keys(errors).length > 0;

  const set = <K extends keyof Draft>(field: K, value: Draft[K]) =>
    setDraft((current) => ({ ...current, [field]: value }));

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (readOnly || busy) return;
    if (Object.keys(validate(draft, sedes)).length > 0) {
      setShowErrors(true);
      return;
    }
    setBusy(true);
    try {
      if (await onSave(fromDraft(draft))) onOpenChange(false);
    } finally {
      setBusy(false);
    }
  };

  const describe = (key: string, help?: string) =>
    [help, errors[key] ? `agenda-${key}-error` : null].filter(Boolean).join(" ") || undefined;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 data-[side=right]:sm:max-w-2xl">
        <form onSubmit={(event) => void submit(event)} noValidate className="flex min-h-0 flex-1 flex-col">
          <SheetHeader className="border-b">
            <SheetTitle>{agenda ? agenda.name : "Nueva agenda"}</SheetTitle>
            <SheetDescription>
              {readOnly
                ? "Solo lectura: las agendas las cambia un admin del laboratorio."
                : "Cuándo ofrece turnos el bot y, para domicilios, desde dónde sale el laboratorio y cuánto cobra."}
            </SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
            <FieldGroup>
              <FieldSet>
                <FieldLegend>General</FieldLegend>
                <Field data-invalid={errors.name ? true : undefined}>
                  <FieldLabel htmlFor="agenda-name">Nombre</FieldLabel>
                  <Input
                    id="agenda-name"
                    name="name"
                    value={draft.name}
                    onChange={(event) => set("name", event.target.value)}
                    required
                    maxLength={LIMITS.name}
                    autoComplete="off"
                    disabled={readOnly}
                    aria-invalid={errors.name ? true : undefined}
                    aria-describedby={describe("name")}
                  />
                  <ErrorText id="name" errors={errors} />
                </Field>
                <Field orientation="horizontal">
                  <Checkbox
                    id="agenda-active"
                    name="active"
                    checked={draft.active}
                    onCheckedChange={(value) => set("active", value === true)}
                    disabled={readOnly}
                  />
                  <FieldLabel htmlFor="agenda-active" className="font-normal">
                    Activa: el bot ofrece sus turnos
                  </FieldLabel>
                </Field>
                <Field data-invalid={errors.text ? true : undefined}>
                  <FieldLabel htmlFor="agenda-text">Texto para el paciente</FieldLabel>
                  <Textarea
                    id="agenda-text"
                    name="patient_text"
                    value={draft.patient_text}
                    onChange={(event) => set("patient_text", event.target.value)}
                    rows={3}
                    disabled={readOnly}
                    aria-invalid={errors.text ? true : undefined}
                    aria-describedby={describe("text", "agenda-text-help")}
                  />
                  <FieldDescription id="agenda-text-help">
                    El bot lo cita tal cual, por ejemplo las indicaciones antes de la extracción.{" "}
                    <span className="tabular">
                      {draft.patient_text.length}/{LIMITS.patientText}
                    </span>
                  </FieldDescription>
                  <ErrorText id="text" errors={errors} />
                </Field>
              </FieldSet>

              <FieldSeparator />

              <FieldSet>
                <FieldLegend>Disponibilidad</FieldLegend>
                <div className="grid gap-4 sm:grid-cols-3">
                  <NumberField
                    id="slot"
                    label="Duración del turno (minutos)"
                    value={draft.slot_minutes}
                    onChange={(value) => set("slot_minutes", value)}
                    readOnly={readOnly}
                    errors={errors}
                  />
                  <NumberField
                    id="notice"
                    label="Preaviso (días)"
                    help="1 = desde mañana, sin importar la hora de hoy."
                    value={draft.notice_days}
                    onChange={(value) => set("notice_days", value)}
                    readOnly={readOnly}
                    errors={errors}
                  />
                  <NumberField
                    id="window"
                    label="Ventana (días)"
                    help="Hasta cuántos días adelante se ofrecen turnos."
                    value={draft.window_days}
                    onChange={(value) => set("window_days", value)}
                    readOnly={readOnly}
                    errors={errors}
                  />
                </div>
                <HoursField hours={draft.hours} readOnly={readOnly} errors={errors} onChange={(hours) => set("hours", hours)} />
              </FieldSet>

              <FieldSeparator />

              <FieldSet>
                <FieldLegend>Domicilio</FieldLegend>
                {sedes.length > 1 ? (
                  <SedeField
                    sedes={sedes}
                    value={draft.sede_id}
                    error={errors.sede}
                    readOnly={readOnly}
                    onChange={(value) => set("sede_id", value)}
                  />
                ) : null}
                <OriginField
                  origin={draft.origin}
                  readOnly={readOnly}
                  onPick={(place) => set("origin", place)}
                  onSessionLost={onSessionLost}
                />
                <BandsField bands={draft.bands} readOnly={readOnly} errors={errors} onChange={(bands) => set("bands", bands)} />
                <ExemptField
                  agenda={agenda}
                  insurers={insurers}
                  insurersFailed={insurersFailed}
                  selected={draft.exempt}
                  readOnly={readOnly}
                  errors={errors}
                  onChange={(exempt) => set("exempt", exempt)}
                />
                <ScheduledField
                  agenda={agenda}
                  insurers={insurers}
                  rows={draft.scheduled}
                  readOnly={readOnly}
                  errors={errors}
                  onChange={(scheduled) => set("scheduled", scheduled)}
                />
              </FieldSet>
            </FieldGroup>
          </div>
          {canEdit ? (
            <SheetFooter className="border-t">
              <div aria-live="polite" className="grid gap-2 empty:hidden">
                {invalid ? (
                  <Alert variant="destructive">
                    <TriangleAlertIcon />
                    <AlertTitle>Revisá los datos marcados.</AlertTitle>
                  </Alert>
                ) : null}
                {error && !invalid ? (
                  <Alert variant="destructive">
                    <TriangleAlertIcon />
                    <AlertTitle>{error}</AlertTitle>
                  </Alert>
                ) : null}
              </div>
              <div className="flex justify-end gap-2">
                <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                  Cancelar
                </Button>
                <Button type="submit" disabled={busy}>
                  {agenda ? "Guardar cambios" : "Crear agenda"}
                </Button>
              </div>
            </SheetFooter>
          ) : null}
        </form>
      </SheetContent>
    </Sheet>
  );
}

type Errors = Record<string, string>;

function ErrorText({ id, errors }: { id: string; errors: Errors }) {
  return errors[id] ? <FieldError id={`agenda-${id}-error`}>{errors[id]}</FieldError> : null;
}

type NumberFieldProps = {
  id: string;
  label: string;
  help?: string;
  value: string;
  readOnly: boolean;
  errors: Errors;
  onChange: (value: string) => void;
};

function NumberField({ id, label, help, value, readOnly, errors, onChange }: NumberFieldProps) {
  const describedBy = [help ? `agenda-${id}-help` : null, errors[id] ? `agenda-${id}-error` : null]
    .filter(Boolean)
    .join(" ");
  return (
    <Field data-invalid={errors[id] ? true : undefined}>
      <FieldLabel htmlFor={`agenda-${id}`}>{label}</FieldLabel>
      <Input
        id={`agenda-${id}`}
        name={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        inputMode="numeric"
        maxLength={3}
        autoComplete="off"
        className="tabular"
        disabled={readOnly}
        aria-invalid={errors[id] ? true : undefined}
        aria-describedby={describedBy || undefined}
      />
      {help ? <FieldDescription id={`agenda-${id}-help`}>{help}</FieldDescription> : null}
      <ErrorText id={id} errors={errors} />
    </Field>
  );
}

type HoursProps = { hours: HoursDraft[]; readOnly: boolean; errors: Errors; onChange: (hours: HoursDraft[]) => void };

/** The weekly rows «Día / Primer turno / Último turno / Lugares por turno»; several per day are allowed. */
function HoursField({ hours, readOnly, errors, onChange }: HoursProps) {
  const setRow = (id: string, field: keyof Omit<HoursDraft, "id">, value: string) =>
    onChange(hours.map((row) => (row.id === id ? { ...row, [field]: value } : row)));
  const addRow = () => {
    const last = hours.at(-1);
    const weekday = last ? String(Math.min(Number(last.weekday) + 1, 6)) : "0";
    onChange([
      ...hours,
      { id: crypto.randomUUID(), weekday, first: last?.first ?? "07:00", last: last?.last ?? "07:00", places: last?.places ?? "" },
    ]);
  };

  return (
    <FieldSet>
      <FieldLegend variant="label">Horarios</FieldLegend>
      <FieldDescription>
        Los turnos empiezan en el primero y avanzan de a la duración hasta el último. Lugares vacío = sin límite.
      </FieldDescription>
      {hours.length === 0 ? <p className="text-sm text-muted-foreground">Sin horarios: el bot no ofrece turnos.</p> : null}
      {hours.map((row, index) => {
        const key = `hour-${row.id}`;
        const rowInvalid = errors[key] ? true : undefined;
        const describedBy = errors[key] ? `agenda-${key}-error` : undefined;
        return (
          <div key={row.id} className="grid gap-1">
            <div className="grid grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_auto] items-end gap-2">
              <Field>
                <FieldLabel htmlFor={`agenda-day-${row.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Día
                </FieldLabel>
                <Select value={row.weekday} onValueChange={(value) => setRow(row.id, "weekday", value)} disabled={readOnly}>
                  <SelectTrigger id={`agenda-day-${row.id}`} className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectGroup>
                      {WEEKDAY_NAMES.map((day, weekday) => (
                        <SelectItem key={day} value={String(weekday)}>
                          {day}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  </SelectContent>
                </Select>
              </Field>
              <Field data-invalid={rowInvalid}>
                <FieldLabel htmlFor={`agenda-first-${row.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Primer turno
                </FieldLabel>
                <Input
                  id={`agenda-first-${row.id}`}
                  type="time"
                  value={row.first}
                  onChange={(event) => setRow(row.id, "first", hhmm(event.target.value))}
                  disabled={readOnly}
                  className="tabular"
                  aria-invalid={rowInvalid}
                  aria-describedby={describedBy}
                />
              </Field>
              <Field data-invalid={rowInvalid}>
                <FieldLabel htmlFor={`agenda-last-${row.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Último turno
                </FieldLabel>
                <Input
                  id={`agenda-last-${row.id}`}
                  type="time"
                  value={row.last}
                  onChange={(event) => setRow(row.id, "last", hhmm(event.target.value))}
                  disabled={readOnly}
                  className="tabular"
                  aria-invalid={rowInvalid}
                  aria-describedby={describedBy}
                />
              </Field>
              <Field data-invalid={rowInvalid}>
                <FieldLabel htmlFor={`agenda-places-${row.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Lugares por turno
                </FieldLabel>
                <Input
                  id={`agenda-places-${row.id}`}
                  value={row.places}
                  onChange={(event) => setRow(row.id, "places", event.target.value)}
                  placeholder="Sin límite"
                  inputMode="numeric"
                  maxLength={4}
                  autoComplete="off"
                  disabled={readOnly}
                  className="tabular"
                  aria-invalid={rowInvalid}
                  aria-describedby={describedBy}
                />
              </Field>
              {readOnly ? (
                <span />
              ) : (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => onChange(hours.filter((other) => other.id !== row.id))}
                  aria-label={`Quitar el horario ${index + 1}`}
                >
                  <XIcon />
                </Button>
              )}
            </div>
            <ErrorText id={key} errors={errors} />
          </div>
        );
      })}
      {readOnly || hours.length >= LIMITS.hours ? null : (
        <Button type="button" variant="outline" size="sm" onClick={addRow} className="justify-self-start">
          <PlusIcon />
          Agregar horario
        </Button>
      )}
    </FieldSet>
  );
}

type OriginProps = {
  origin: Place | null;
  readOnly: boolean;
  onPick: (place: Place) => void;
  onSessionLost: () => void;
};

/** «Sede de las visitas»: the order of a home visit is written to this sede (ADR 0107). */
function SedeField({
  sedes,
  value,
  error,
  readOnly,
  onChange,
}: {
  sedes: SedeRef[];
  value: string;
  error: string | undefined;
  readOnly: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor="agenda-sede">Sede de las visitas</FieldLabel>
      <Select value={value || undefined} onValueChange={onChange} disabled={readOnly}>
        <SelectTrigger
          id="agenda-sede"
          className="w-full"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? "agenda-sede-help agenda-sede-error" : "agenda-sede-help"}
        >
          <SelectValue placeholder="Elegí una sede" />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            {sedes.map((sede) => (
              <SelectItem key={sede.id} value={sede.id}>
                {sede.name}
              </SelectItem>
            ))}
          </SelectGroup>
        </SelectContent>
      </Select>
      <FieldDescription id="agenda-sede-help">El pedido de un domicilio se carga en esta sede.</FieldDescription>
      {error ? <FieldError id="agenda-sede-error">{error}</FieldError> : null}
    </Field>
  );
}

/** «Dirección de salida»: located with Georef from here; saving never locates. */
function OriginField({ origin, readOnly, onPick, onSessionLost }: OriginProps) {
  const [address, setAddress] = useState("");
  const [locality, setLocality] = useState("");
  const [result, setResult] = useState<LocateResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const edit = (setter: (value: string) => void, value: string) => {
    setter(value);
    setResult(null);
    setProblem(null);
  };

  const locate = async () => {
    if (busy) return;
    if (!locality.trim()) {
      setProblem("Escribí la localidad.");
      return;
    }
    setBusy(true);
    setProblem(null);
    setResult(null);
    try {
      const found = await agendasApi.locate(address.trim(), locality.trim());
      if (found.area === null) setProblem("No encontramos esa localidad.");
      else setResult(found);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        onSessionLost();
        return;
      }
      setProblem(
        (err instanceof ApiError ? agendaErrorMessage(err.code) : null) ?? "No pudimos ubicar la dirección. Intentá de nuevo.",
      );
    } finally {
      setBusy(false);
    }
  };

  // Enter in these inputs locates instead of saving the whole agenda.
  const onEnter = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    event.preventDefault();
    void locate();
  };

  const picked = (place: Place) => `${place.lat},${place.lon},${place.normalized}`;

  return (
    <FieldSet>
      <FieldLegend variant="label">Dirección de salida</FieldLegend>
      <FieldDescription>Desde donde salen las visitas: el bot calcula la distancia en línea recta.</FieldDescription>
      {origin ? (
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
          <MapPinIcon className="size-4 text-muted-foreground" aria-hidden="true" />
          <span className="font-medium">{origin.normalized}</span>
          {origin.exact ? null : <span className="text-muted-foreground">(centro de la localidad)</span>}
          <a
            href={mapsHref(origin)}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline"
          >
            Ver en el mapa
            <ExternalLinkIcon className="size-3.5" aria-hidden="true" />
            <span className="sr-only">(se abre en otra pestaña)</span>
          </a>
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">Sin dirección de salida: el bot no puede calcular el precio.</p>
      )}
      {readOnly ? null : (
        <>
          <div className="grid grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_auto] items-end gap-2">
            <Field>
              <FieldLabel htmlFor="agenda-origin-address">Calle y número</FieldLabel>
              <Input
                id="agenda-origin-address"
                value={address}
                onChange={(event) => edit(setAddress, event.target.value)}
                onKeyDown={onEnter}
                maxLength={200}
                autoComplete="off"
                enterKeyHint="search"
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="agenda-origin-locality">Localidad</FieldLabel>
              <Input
                id="agenda-origin-locality"
                value={locality}
                onChange={(event) => edit(setLocality, event.target.value)}
                onKeyDown={onEnter}
                maxLength={100}
                autoComplete="off"
                enterKeyHint="search"
              />
            </Field>
            <Button type="button" variant="outline" onClick={() => void locate()} disabled={busy}>
              Ubicar
            </Button>
          </div>
          <div aria-live="polite" className="grid gap-2 empty:hidden">
            {problem ? <p className="text-sm text-destructive">{problem}</p> : null}
            {result && result.candidates.length > 0 ? (
              <RadioGroup
                aria-label="Direcciones encontradas"
                value={origin ? picked(origin) : ""}
                onValueChange={(value) => {
                  const place = result.candidates.find((candidate) => picked(candidate) === value);
                  if (place) onPick(place);
                }}
              >
                {result.candidates.map((candidate, index) => (
                  <Field key={picked(candidate)} orientation="horizontal">
                    <RadioGroupItem value={picked(candidate)} id={`agenda-candidate-${index}`} />
                    <FieldLabel htmlFor={`agenda-candidate-${index}`} className="font-normal">
                      {candidate.normalized}
                    </FieldLabel>
                  </Field>
                ))}
              </RadioGroup>
            ) : null}
            {result && result.candidates.length === 0 && result.area ? (
              <div className="grid gap-2">
                <p className="text-sm text-muted-foreground">No encontramos esa dirección en la localidad.</p>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="justify-self-start"
                  onClick={() => result.area && onPick(result.area)}
                >
                  Usar el centro de {result.area.normalized}
                </Button>
              </div>
            ) : null}
          </div>
        </>
      )}
    </FieldSet>
  );
}

type BandsProps = { bands: BandDraft[]; readOnly: boolean; errors: Errors; onChange: (bands: BandDraft[]) => void };

/** «Tramos por distancia»: «hasta N km → $ precio»; the last one is the farthest the laboratory goes. */
function BandsField({ bands, readOnly, errors, onChange }: BandsProps) {
  const setBand = (id: string, field: "km" | "amount", value: string) =>
    onChange(bands.map((band) => (band.id === id ? { ...band, [field]: value } : band)));
  const farthest = bands
    .filter((band) => !isBlankBand(band))
    .map((band) => kmOf(band.km))
    .filter((km) => km > 0)
    .at(-1);

  return (
    <FieldSet>
      <FieldLegend variant="label">Tramos por distancia</FieldLegend>
      <FieldDescription>
        El bot cobra el precio del primer tramo que alcanza la distancia, en pesos y sin centavos. Sin tramos, deriva
        el precio al mostrador.
      </FieldDescription>
      {bands.map((band, index) => {
        const key = `band-${band.id}`;
        const rowInvalid = errors[key] ? true : undefined;
        const describedBy = errors[key] ? `agenda-${key}-error` : undefined;
        return (
          <div key={band.id} className="grid gap-1">
            <div className="flex items-end gap-2">
              <Field className="w-36" data-invalid={rowInvalid}>
                <FieldLabel htmlFor={`agenda-km-${band.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Hasta (km)
                </FieldLabel>
                <Input
                  id={`agenda-km-${band.id}`}
                  value={band.km}
                  onChange={(event) => setBand(band.id, "km", event.target.value)}
                  placeholder="4"
                  inputMode="decimal"
                  autoComplete="off"
                  disabled={readOnly}
                  className="tabular"
                  aria-invalid={rowInvalid}
                  aria-describedby={describedBy}
                />
              </Field>
              <Field className="w-40" data-invalid={rowInvalid}>
                <FieldLabel htmlFor={`agenda-amount-${band.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Precio
                </FieldLabel>
                <Input
                  id={`agenda-amount-${band.id}`}
                  value={band.amount}
                  onChange={(event) => setBand(band.id, "amount", event.target.value)}
                  placeholder="5000"
                  inputMode="numeric"
                  autoComplete="off"
                  disabled={readOnly}
                  className="tabular"
                  aria-invalid={rowInvalid}
                  aria-describedby={describedBy}
                />
              </Field>
              {readOnly ? null : (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => onChange(bands.filter((other) => other.id !== band.id))}
                  aria-label={`Quitar el tramo ${index + 1}`}
                >
                  <XIcon />
                </Button>
              )}
            </div>
            <ErrorText id={key} errors={errors} />
          </div>
        );
      })}
      {farthest ? <p className="text-sm text-muted-foreground">Más de {kmText(farthest)}: no llegamos.</p> : null}
      {readOnly || bands.length >= LIMITS.bands ? null : (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => onChange([...bands, { id: crypto.randomUUID(), km: "", amount: "" }])}
          className="justify-self-start"
        >
          <PlusIcon />
          Agregar tramo
        </Button>
      )}
    </FieldSet>
  );
}

type ScheduledProps = {
  agenda: AgendaOut | null;
  insurers: Insurer[] | null;
  rows: ScheduledDraft[];
  readOnly: boolean;
  errors: Errors;
  onChange: (rows: ScheduledDraft[]) => void;
};

/** «Obras sociales que agendan el domicilio» (Método): the bot asks no address nor slot and quotes the text. */
function ScheduledField({ agenda, insurers, rows, readOnly, errors, onChange }: ScheduledProps) {
  const saved = agenda?.home_visit?.insurer_scheduled ?? [];
  const options: Insurer[] =
    insurers ?? saved.flatMap((row) => (row.name ? [{ key: row.key, name: row.name }] : []));
  const update = (id: string, change: Partial<ScheduledDraft>) =>
    onChange(rows.map((row) => (row.id === id ? { ...row, ...change } : row)));

  return (
    <FieldSet>
      <FieldLegend variant="label">Obras sociales que agendan el domicilio</FieldLegend>
      <FieldDescription>
        Sus pacientes piden la visita a su cobertura: el bot no pide dirección ni turno y les dice cómo pedirla, con
        este texto tal cual.
      </FieldDescription>
      {rows.map((row, index) => {
        const error = errors[`scheduled-${row.id}`];
        const known = options.some((insurer) => insurer.key === row.key);
        return (
          <div key={row.id} className="grid gap-2 rounded-md border p-3">
            <div className="grid gap-2 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_auto] sm:items-start">
              <Field data-invalid={error ? true : undefined}>
                <FieldLabel htmlFor={`agenda-scheduled-${row.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Obra social
                </FieldLabel>
                <Select value={row.key || undefined} onValueChange={(key) => update(row.id, { key })} disabled={readOnly}>
                  <SelectTrigger id={`agenda-scheduled-${row.id}`} className="w-full" aria-invalid={error ? true : undefined}>
                    <SelectValue placeholder="Elegí una" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectGroup>
                      {!known && row.key ? <SelectItem value={row.key}>{row.key} (ya no está)</SelectItem> : null}
                      {options.map((insurer) => (
                        <SelectItem key={insurer.key} value={insurer.key}>
                          {insurer.name}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  </SelectContent>
                </Select>
              </Field>
              <Field data-invalid={error ? true : undefined}>
                <FieldLabel htmlFor={`agenda-scheduled-text-${row.id}`} className={index === 0 ? undefined : "sr-only"}>
                  Cómo lo pide el paciente
                </FieldLabel>
                <Input
                  id={`agenda-scheduled-text-${row.id}`}
                  value={row.text}
                  maxLength={LIMITS.scheduledText}
                  placeholder="Con Método el domicilio lo pedís llamando al 3754-7777."
                  onChange={(event) => update(row.id, { text: event.target.value })}
                  disabled={readOnly}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? `agenda-scheduled-${row.id}-error` : undefined}
                />
              </Field>
              {readOnly ? null : (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label="Quitar obra social"
                  className={index === 0 ? "sm:mt-6" : undefined}
                  onClick={() => onChange(rows.filter((other) => other.id !== row.id))}
                >
                  <XIcon />
                </Button>
              )}
            </div>
            {error ? <FieldError id={`agenda-scheduled-${row.id}-error`}>{error}</FieldError> : null}
          </div>
        );
      })}
      {readOnly || rows.length >= LIMITS.scheduled ? null : (
        <Button
          type="button"
          variant="outline"
          className="w-full"
          onClick={() => onChange([...rows, { id: crypto.randomUUID(), key: "", text: "" }])}
        >
          <PlusIcon />
          Agregar obra social
        </Button>
      )}
    </FieldSet>
  );
}

type ExemptProps = {
  agenda: AgendaOut | null;
  insurers: Insurer[] | null;
  insurersFailed: boolean;
  selected: string[];
  readOnly: boolean;
  errors: Errors;
  onChange: (keys: string[]) => void;
};

/** «Obras sociales sin cargo», picked from the coverage list; keys no longer in it are listed apart. */
function ExemptField({ agenda, insurers, insurersFailed, selected, readOnly, errors, onChange }: ExemptProps) {
  const saved = agenda?.home_visit?.exempt_insurers ?? [];
  const names = new Map(saved.map((insurer) => [insurer.key, insurer.name]));
  // Without the coverage list, the agenda's own names stand in (read-only operators, or a failed load).
  const options: Insurer[] =
    insurers ?? saved.flatMap((insurer) => (insurer.name ? [{ key: insurer.key, name: insurer.name }] : []));
  const known = new Set(options.map((insurer) => insurer.key));
  const chosen = new Set(selected);
  const gone = selected.filter((key) => (insurers ? !known.has(key) : names.get(key) === null));
  const toggle = (key: string, checked: boolean) =>
    onChange(checked ? [...selected, key] : selected.filter((other) => other !== key));

  return (
    <FieldSet data-invalid={errors.exempt ? true : undefined}>
      <FieldLegend variant="label">Obras sociales sin cargo</FieldLegend>
      <FieldDescription>Sus pacientes no pagan el domicilio.</FieldDescription>
      {insurersFailed ? (
        <p className="text-sm text-destructive">No se pudo cargar la lista de obras sociales: quedan las elegidas.</p>
      ) : null}
      {insurers !== null && insurers.length === 0 ? (
        <p className="text-sm text-muted-foreground">El laboratorio todavía no cargó Obras sociales.</p>
      ) : null}
      {options.length > 0 ? (
        <div className="grid max-h-64 gap-2 overflow-y-auto rounded-md border p-3 sm:grid-cols-2">
          {options.map((insurer, index) => (
            <Field key={insurer.key} orientation="horizontal">
              <Checkbox
                id={`agenda-exempt-${index}`}
                checked={chosen.has(insurer.key)}
                onCheckedChange={(value) => toggle(insurer.key, value === true)}
                disabled={readOnly}
              />
              <FieldLabel htmlFor={`agenda-exempt-${index}`} className="font-normal">
                {insurer.name}
              </FieldLabel>
            </Field>
          ))}
        </div>
      ) : null}
      {gone.length > 0 ? (
        <Alert variant="destructive">
          <TriangleAlertIcon />
          <AlertTitle>Ya no está en Obras sociales: sus pacientes pagarían</AlertTitle>
          <AlertDescription>
            <ul className="grid w-full gap-1">
            {gone.map((key) => (
              <li key={key} className="flex items-center justify-between gap-2 text-sm">
                <span className="font-mono text-xs">{key}</span>
                {readOnly ? null : (
                  <Button type="button" variant="ghost" size="sm" onClick={() => toggle(key, false)}>
                    Quitar
                  </Button>
                )}
              </li>
            ))}
            </ul>
          </AlertDescription>
        </Alert>
      ) : null}
      <ErrorText id="exempt" errors={errors} />
    </FieldSet>
  );
}
