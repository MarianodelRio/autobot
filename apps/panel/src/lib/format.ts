const MADRID = "Europe/Madrid";
const dtf = (opts: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("es-ES", {
    timeZone: MADRID,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    ...opts,
  });
const dateTimeFmt = dtf({
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const dateTimeSecondsFmt = dtf({
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const dateFmt = dtf({});

export function formatDateTime(date: string | Date): string {
  return dateTimeFmt.format(new Date(date)).replace(", ", " ");
}

export function formatDateTimeSeconds(date: string | Date): string {
  return dateTimeSecondsFmt.format(new Date(date)).replace(", ", " ");
}

export function formatDate(date: string | Date): string {
  return dateFmt.format(new Date(date));
}

const RELATIVE_STEPS: [limit: number, divisor: number, unit: string][] = [
  [3600, 60, "min"],
  [86400, 3600, "h"],
];
const LAST_STEP: [divisor: number, unit: string] = [86400, "d"];

function span(diffS: number): string {
  if (diffS < 60) return `${diffS} s`;
  const step = RELATIVE_STEPS.find(([limit]) => diffS < limit);
  const [divisor, unit] = step ? [step[1], step[2]] : LAST_STEP;
  return `${Math.floor(diffS / divisor)} ${unit}`;
}

/** Compact relative time ("hace 12 s", "hace 3 min"; "en 3 d" for a future date),
 * used across the Resumen screen. */
export function formatRelative(
  date: string | Date,
  now: Date = new Date(),
): string {
  const signed = Math.round((now.getTime() - new Date(date).getTime()) / 1000);
  if (signed === 0) return "justo ahora";
  // A date in the future (an invite's expiry) must not read as "justo ahora".
  if (signed < 0) return `en ${span(-signed)}`;
  return `hace ${span(signed)}`;
}

export function formatEur(value: number): string {
  return new Intl.NumberFormat("es-ES", {
    style: "currency",
    currency: "EUR",
  }).format(value);
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat("es-ES", { useGrouping: true }).format(value);
}

const BYTE_UNITS = ["B", "KB", "MB", "GB", "TB"];

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const exponent = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    BYTE_UNITS.length - 1,
  );
  const value = bytes / 1024 ** exponent;
  return `${value.toFixed(value < 10 ? 1 : 0)} ${BYTE_UNITS[exponent]}`;
}

/** An ISO instant as the value of an `<input type="datetime-local">` (browser time zone). */
export function toLocalInput(iso: string): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** The inverse: a `datetime-local` value back to an ISO instant ("" if empty or invalid). */
export function fromLocalInput(value: string): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toISOString();
}

/** A duration in seconds as "45 s", "7 min" or "2 h 05 min". */
export function formatAge(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const minutes = Math.floor(s / 60);
  if (minutes < 60) return `${minutes} min`;
  const rest = String(minutes % 60).padStart(2, "0");
  return `${Math.floor(minutes / 60)} h ${rest} min`;
}
