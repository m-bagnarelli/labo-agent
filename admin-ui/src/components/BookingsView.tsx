import { useCallback, useEffect, useState, type FormEvent } from "react";
import { CalendarCheckIcon, ChevronLeftIcon, ChevronRightIcon, CircleAlertIcon, InfoIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { kmText, type Place } from "../lib/agendas";
import {
  addressText,
  approximateNote,
  bookingErrorMessage,
  bookingsApi,
  bookingsHref,
  dayFromHash,
  isDay,
  longDay,
  priceText,
  sameInstant,
  shiftDay,
  slotLabel,
  timeRange,
  todayInArgentina,
  type BookingOut,
  type FreeSlot,
} from "../lib/bookings";
import { formatPhone } from "../lib/time";
import { ApiError } from "../lib/types";
import { SettingsPage } from "./SettingsLayout";
import { Alert, AlertTitle } from "@/components/ui/alert";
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
import { Button } from "@/components/ui/button";
import { ButtonGroup } from "@/components/ui/button-group";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Empty, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Item, ItemActions, ItemContent } from "@/components/ui/item";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Skeleton } from "@/components/ui/skeleton";

const NO_NOTICE = "El paciente no recibe ningún aviso: escribile vos.";
const GONE = "Esa reserva ya no estaba: alguien la canceló o la movió.";

type Notice = { tone: "info" | "error"; text: string };

function lostSession(err: unknown): boolean {
  return err instanceof ApiError && err.status === 403;
}

function capitalized(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

type Props = { onSessionLost: () => void };

/** One day's bookings in order, to plan the extraccionista's route, with cancel and move (ADR 0107). Front-desk
 * work for every operator, not configuration. Neither action messages the patient. */
export function BookingsView({ onSessionLost }: Props) {
  const today = todayInArgentina();
  const [day, setDay] = useState(() => dayFromHash() ?? todayInArgentina());
  // Keyed by day: another day's rows never show as this one's.
  const [loaded, setLoaded] = useState<{ day: string; rows: BookingOut[] } | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [moving, setMoving] = useState<BookingOut | null>(null);
  const [cancelling, setCancelling] = useState<BookingOut | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);

  const load = useCallback(
    async (target: string, signal?: AbortSignal) => {
      try {
        const rows = await bookingsApi.list(target, signal);
        setLoaded({ day: target, rows });
        setLoadFailed(false);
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
    void load(day, controller.signal);
    return () => controller.abort();
  }, [day, load]);

  // A link to another day (the dossier's «Ver en Reservas») while the view is open.
  useEffect(() => {
    const onHash = () => {
      const linked = dayFromHash();
      if (linked) setDay(linked);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const changeDay = (next: string) => {
    // A cleared date input is not a day to load. A half-typed year («0002») is: the next keystroke aborts it.
    if (!isDay(next) || next === day) return;
    setDay(next);
    setLoadFailed(false);
    setNotice(null);
    // A reload stays on this day.
    window.history.replaceState(null, "", bookingsHref(next));
  };

  const rows = loaded?.day === day ? loaded.rows : null;

  const cancel = async (booking: BookingOut) => {
    setPendingId(booking.id);
    try {
      await bookingsApi.cancel(booking.id);
      setNotice({ tone: "info", text: `Reserva de ${slotLabel(booking.starts_at, booking.ends_at)} cancelada. ${NO_NOTICE}` });
    } catch (err) {
      if (lostSession(err)) {
        onSessionLost();
        return;
      }
      setNotice(
        err instanceof ApiError && err.status === 404
          ? { tone: "error", text: GONE }
          : { tone: "error", text: "No se pudo cancelar la reserva." },
      );
    } finally {
      setPendingId(null);
    }
    await load(day);
  };

  // Stable: the move dialog reads its free slots again when these change.
  const moved = useCallback(
    (booking: BookingOut) => {
      setMoving(null);
      setNotice({ tone: "info", text: `Reserva movida a ${slotLabel(booking.starts_at, booking.ends_at)}. ${NO_NOTICE}` });
      // The move's answer has no phone: the day is read again.
      void load(day);
    },
    [day, load],
  );

  const gone = useCallback(() => {
    setMoving(null);
    setNotice({ tone: "error", text: GONE });
    void load(day);
  }, [day, load]);

  const closeMove = useCallback(() => setMoving(null), []);

  return (
    <SettingsPage
      title="Reservas"
      description="Las reservas de cada día en orden, para armar el recorrido de la extraccionista. Mover o cancelar una reserva no le avisa al paciente."
      actions={<DayPicker day={day} today={today} onChange={changeDay} />}
    >
      <div aria-live="polite">
        {notice ? (
          <Alert variant={notice.tone === "error" ? "destructive" : "default"}>
            {notice.tone === "error" ? <CircleAlertIcon /> : <InfoIcon />}
            <AlertTitle>{notice.text}</AlertTitle>
          </Alert>
        ) : null}
      </div>

      <section aria-labelledby="bookings-day-title" className="grid gap-3">
        <h3 id="bookings-day-title" className="font-heading text-base font-semibold">
          {capitalized(longDay(day))}
          {rows && rows.length > 0 ? (
            <span className="ml-2 text-sm font-normal text-muted-foreground">
              {rows.length === 1 ? "1 reserva" : `${rows.length} reservas`}
            </span>
          ) : null}
        </h3>
        <DayBookings
          rows={rows}
          loadFailed={loadFailed}
          pendingId={pendingId}
          onRetry={() => void load(day)}
          onMove={setMoving}
          onCancel={setCancelling}
        />
      </section>

      <MoveDialog
        booking={moving}
        onClose={closeMove}
        onMoved={moved}
        onGone={gone}
        onSessionLost={onSessionLost}
      />

      <AlertDialog open={cancelling !== null} onOpenChange={(next) => !next && setCancelling(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Cancelar esta reserva?</AlertDialogTitle>
            <AlertDialogDescription>
              {cancelling ? `${slotLabel(cancelling.starts_at, cancelling.ends_at)}. ` : null}
              Se libera el lugar. {NO_NOTICE}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Volver</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => cancelling && void cancel(cancelling)}>
              Cancelar reserva
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsPage>
  );
}

type DayPickerProps = { day: string; today: string; onChange: (day: string) => void };

/** Previous / next day around a native date input, and back to today. */
function DayPicker({ day, today, onChange }: DayPickerProps) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <ButtonGroup>
        <Button variant="outline" size="icon" aria-label="Día anterior" onClick={() => onChange(shiftDay(day, -1))}>
          <ChevronLeftIcon />
        </Button>
        <label htmlFor="bookings-day" className="sr-only">
          Día
        </label>
        <Input
          id="bookings-day"
          type="date"
          value={day}
          onChange={(event) => onChange(event.target.value)}
          className="w-40 tabular"
        />
        <Button variant="outline" size="icon" aria-label="Día siguiente" onClick={() => onChange(shiftDay(day, 1))}>
          <ChevronRightIcon />
        </Button>
      </ButtonGroup>
      <Button variant="outline" disabled={day === today} onClick={() => onChange(today)}>
        Hoy
      </Button>
    </div>
  );
}

type DayProps = {
  /** null while the day loads. */
  rows: BookingOut[] | null;
  loadFailed: boolean;
  pendingId: string | null;
  onRetry: () => void;
  onMove: (booking: BookingOut) => void;
  onCancel: (booking: BookingOut) => void;
};

/** The day's list, or why there is none yet. */
function DayBookings({ rows, loadFailed, pendingId, onRetry, onMove, onCancel }: DayProps) {
  return (
    <>
      {loadFailed ? (
        <div className="flex flex-wrap items-center gap-3">
          <p className="text-sm text-destructive">No se pudieron cargar las reservas.</p>
          <Button variant="outline" size="sm" onClick={onRetry}>
            Reintentar
          </Button>
        </div>
      ) : null}
      {rows === null && !loadFailed ? (
        <div className="grid gap-2">
          <Skeleton className="h-24" />
          <Skeleton className="h-24" />
        </div>
      ) : null}
      {rows?.length === 0 ? (
        <Empty className="border">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <CalendarCheckIcon />
            </EmptyMedia>
            <EmptyTitle>No hay reservas para este día.</EmptyTitle>
          </EmptyHeader>
        </Empty>
      ) : null}
      {rows && rows.length > 0 ? (
        <ol className="grid gap-2">
          {rows.map((booking) => (
            <BookingItem
              key={booking.id}
              booking={booking}
              pending={pendingId === booking.id}
              onMove={() => onMove(booking)}
              onCancel={() => onCancel(booking)}
            />
          ))}
        </ol>
      ) : null}
    </>
  );
}

type ItemProps = { booking: BookingOut; pending: boolean; onMove: () => void; onCancel: () => void };

/** One booking as the extraccionista needs it: when, where, how much, who. */
function BookingItem({ booking, pending, onMove, onCancel }: ItemProps) {
  const home = booking.home_visit;
  const place = home?.place ?? null;
  const facts = [
    home?.km !== null && home?.km !== undefined ? kmText(home.km) : null,
    home ? priceText(home) : null,
    booking.wa_phone ? formatPhone(booking.wa_phone) : null,
  ].filter((fact): fact is string => fact !== null);
  return (
    <Item asChild variant="outline" className="items-start">
      <li>
        <ItemContent className="min-w-0 gap-1.5">
          <p className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
            <span className="font-mono text-sm font-medium tabular">{timeRange(booking.starts_at, booking.ends_at)}</span>
            <span className="text-xs text-muted-foreground">{booking.agenda_name}</span>
          </p>
          <BookingAddress place={place} floorApartment={home?.floor_apartment ?? ""} directions={home?.directions ?? ""} />
          {facts.length > 0 ? <p className="text-sm text-muted-foreground tabular">{facts.join(" · ")}</p> : null}
          <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
            {home?.map_url ? (
              <a
                href={home.map_url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-primary underline-offset-4 hover:underline"
              >
                Ver en el mapa
                <span className="sr-only"> (se abre en otra pestaña)</span>
              </a>
            ) : null}
            {booking.conversation_id ? (
              <a
                href={`#/conversaciones/${booking.conversation_id}`}
                className="text-primary underline-offset-4 hover:underline"
              >
                Ver conversación
              </a>
            ) : null}
          </p>
        </ItemContent>
        <ItemActions>
          <Button variant="outline" size="sm" disabled={pending} onClick={onMove}>
            Mover
          </Button>
          <Button variant="outline" size="sm" disabled={pending} onClick={onCancel}>
            Cancelar
          </Button>
        </ItemActions>
      </li>
    </Item>
  );
}

type AddressProps = { place: Place | null; floorApartment: string; directions: string };

/** Where to go: Georef's address, or what the patient wrote near the locality's centre. */
function BookingAddress({ place, floorApartment, directions }: AddressProps) {
  if (!place) return <p className="text-sm text-muted-foreground">Sin dirección</p>;
  const approximate = approximateNote(place);
  return (
    <div className="grid gap-0.5">
      <p className="text-sm font-medium text-pretty">{addressText(place)}</p>
      {approximate ? <p className="text-xs text-human">{approximate}</p> : null}
      {floorApartment ? <p className="text-sm">Piso / depto: {floorApartment}</p> : null}
      {directions ? <p className="text-sm text-pretty text-muted-foreground">{directions}</p> : null}
    </div>
  );
}

type MoveProps = {
  /** The booking moved; null closes the dialog. */
  booking: BookingOut | null;
  onClose: () => void;
  onMoved: (booking: BookingOut) => void;
  /** The booking is no longer there (cancelled or moved meanwhile). */
  onGone: () => void;
  onSessionLost: () => void;
};

function MoveDialog({ booking, onClose, ...props }: MoveProps) {
  return (
    <Dialog
      open={booking !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="sm:max-w-md">
        {/* Mounted per opening: the free slots are read fresh. */}
        {booking ? <MoveForm booking={booking} {...props} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function MoveForm({ booking, onMoved, onGone, onSessionLost }: Omit<MoveProps, "booking" | "onClose"> & { booking: BookingOut }) {
  const [slots, setSlots] = useState<FreeSlot[] | null>(null);
  const [slotsFailed, setSlotsFailed] = useState(false);
  const [picked, setPicked] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadSlots = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const free = await bookingsApi.slots(booking.id, signal);
        // Its own slot is where it already is.
        setSlots(free.filter((slot) => !sameInstant(slot.starts_at, booking.starts_at)));
        setSlotsFailed(false);
      } catch (err) {
        if (isAbortError(err)) return;
        if (lostSession(err)) {
          onSessionLost();
          return;
        }
        if (err instanceof ApiError && err.status === 404) {
          onGone();
          return;
        }
        setSlotsFailed(true);
      }
    },
    [booking.id, booking.starts_at, onGone, onSessionLost],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadSlots(controller.signal);
    return () => controller.abort();
  }, [loadSlots]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!picked || saving) return;
    setSaving(true);
    setError(null);
    try {
      onMoved(await bookingsApi.move(booking.id, picked));
    } catch (err) {
      if (lostSession(err)) {
        onSessionLost();
        return;
      }
      if (err instanceof ApiError && err.status === 404) {
        onGone();
        return;
      }
      const taken = err instanceof ApiError && err.status === 409 ? bookingErrorMessage(err.code) : null;
      setError(taken ?? "No se pudo mover la reserva.");
      if (taken) {
        setPicked("");
        void loadSlots();
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="grid gap-4">
      <DialogHeader>
        <DialogTitle>Mover la reserva</DialogTitle>
        <DialogDescription>
          Ahora: {slotLabel(booking.starts_at, booking.ends_at)}. {NO_NOTICE}
        </DialogDescription>
      </DialogHeader>
      {slotsFailed ? <p className="text-sm text-destructive">No se pudieron cargar los turnos libres.</p> : null}
      {slots === null && !slotsFailed ? (
        <div className="grid gap-2">
          <Skeleton className="h-6" />
          <Skeleton className="h-6" />
          <Skeleton className="h-6" />
        </div>
      ) : null}
      {slots?.length === 0 ? (
        <p className="text-sm text-muted-foreground">No hay otros turnos libres en esta agenda.</p>
      ) : null}
      {slots && slots.length > 0 ? (
        <FieldSet>
          <FieldLegend variant="label">Turno libre</FieldLegend>
          <RadioGroup value={picked} onValueChange={setPicked} className="max-h-72 overflow-y-auto overscroll-contain p-1">
            {slots.map((slot, index) => (
              <Field key={slot.starts_at} orientation="horizontal">
                <RadioGroupItem value={slot.starts_at} id={`move-slot-${index}`} />
                <FieldLabel htmlFor={`move-slot-${index}`} className="font-normal">
                  <span className="tabular">{slotLabel(slot.starts_at, slot.ends_at)}</span>
                  {slot.places_left !== null ? (
                    <span className="text-muted-foreground">
                      {slot.places_left === 1 ? "· queda 1 lugar" : `· quedan ${slot.places_left} lugares`}
                    </span>
                  ) : null}
                </FieldLabel>
              </Field>
            ))}
          </RadioGroup>
        </FieldSet>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Volver
          </Button>
        </DialogClose>
        <Button type="submit" disabled={!picked || saving}>
          {saving ? "Moviendo…" : "Mover"}
        </Button>
      </DialogFooter>
    </form>
  );
}
