import { kmText } from "../lib/agendas";
import {
  addressText,
  approximateNote,
  argentinaDay,
  bookingsHref,
  priceText,
  slotLabel,
  type BookingOut,
} from "../lib/bookings";
import { DossierSection, Facts } from "./DossierFacts";

/** The request's home visit (ADR 0107): when, where and how much, with the map and the day in Reservas. */
export function DossierBooking({ booking }: { booking: BookingOut }) {
  const home = booking.home_visit;
  const place = home?.place ?? null;
  const approximate = place ? approximateNote(place) : null;
  return (
    <DossierSection title="Domicilio">
      <Facts
        empty=""
        facts={[
          { label: "Turno", value: <span className="tabular">{slotLabel(booking.starts_at, booking.ends_at)}</span> },
          {
            label: "Dirección",
            value: place ? (
              <>
                {addressText(place)}
                {approximate ? <span className="block text-xs text-human">{approximate}</span> : null}
              </>
            ) : (
              <span className="text-muted-foreground">Sin dirección</span>
            ),
          },
          { label: "Piso / depto", value: home?.floor_apartment || null },
          { label: "Indicaciones", value: home?.directions || null },
          {
            label: "Distancia",
            value: home?.km !== null && home?.km !== undefined ? <span className="tabular">{kmText(home.km)}</span> : null,
          },
          { label: "Precio", value: home ? <span className="tabular">{priceText(home)}</span> : null },
        ]}
      />
      <p className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm">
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
        <a href={bookingsHref(argentinaDay(booking.starts_at))} className="text-primary underline-offset-4 hover:underline">
          Ver en Reservas
        </a>
      </p>
    </DossierSection>
  );
}
