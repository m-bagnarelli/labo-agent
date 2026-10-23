export function formatWait(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "sin reloj";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "sin reloj";
  const minutes = Math.max(0, Math.round((now - then) / 60_000));
  if (minutes < 1) return "recién";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours < 24) return rest ? `${hours} h ${rest} min` : `${hours} h`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 día" : `${days} días`;
}

export function formatClock(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit" });
}

export function dayKey(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "unknown";
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function formatDay(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("es-AR", {
    weekday: "long",
    day: "numeric",
    month: "long",
  });
}

/** Day and short month (`20 oct`), for a value that must fit one line of the dossier. */
export function formatShortDay(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("es-AR", { day: "numeric", month: "short" }).replace(/\.$/, "");
}

export function formatPhone(phone: string): string {
  if (phone.startsWith("549") && phone.length >= 12) {
    return `+54 9 ${phone.slice(3, 5)} ${phone.slice(5, 9)}-${phone.slice(9)}`;
  }
  return phone;
}

const DOCUMENT_NUMBER = new Intl.NumberFormat("es-AR");

/** Group a digit-only DNI / document for the dossier (`20020779` → `20.020.779`). */
export function formatDocumentNumber(value: string): string {
  const digits = value.replace(/\D/g, "");
  if (!digits || digits !== value.replace(/[.\s]/g, "")) return value;
  const n = Number(digits);
  if (!Number.isSafeInteger(n)) return value;
  return DOCUMENT_NUMBER.format(n);
}
