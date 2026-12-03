/**
 * Shared India Standard Time (IST) date and timestamp formatters.
 *
 * Needed because the backend stores and returns UTC timestamps while the UI displays dates and
 * times in Asia/Kolkata (IST) consistently across screens regardless of the browser's OS zone.
 */

export const IST_TIME_ZONE = "Asia/Kolkata";

const IST_DATE_TIME_FORMATTER = new Intl.DateTimeFormat("en-CA", {
  timeZone: IST_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

const IST_DATE_FORMATTER = new Intl.DateTimeFormat("en-CA", {
  timeZone: IST_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

const DATE_ONLY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

function partsMap(
  formatter: Intl.DateTimeFormat,
  date: Date,
): Record<string, string> {
  const parts: Record<string, string> = {};
  for (const part of formatter.formatToParts(date)) {
    if (part.type !== "literal") parts[part.type] = part.value;
  }
  return parts;
}

/** Formats a UTC ISO timestamp as "YYYY-MM-DD HH:MM IST", or "—" when missing or invalid. */
export function formatDateTimeIST(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const { year, month, day, hour, minute } = partsMap(
    IST_DATE_TIME_FORMATTER,
    date,
  );
  return `${year}-${month}-${day} ${hour}:${minute} IST`;
}

/**
 * Formats a server timestamp as an IST calendar date ("YYYY-MM-DD"), or "—" when missing/invalid.
 * Preserves bare date-only strings ("YYYY-MM-DD") without timezone shifting.
 */
export function formatDateIST(value: string | null | undefined): string {
  if (!value) return "—";
  const trimmed = value.trim();
  if (DATE_ONLY_PATTERN.test(trimmed)) return trimmed;
  const date = new Date(trimmed);
  if (Number.isNaN(date.getTime())) return "—";
  const { year, month, day } = partsMap(IST_DATE_FORMATTER, date);
  return `${year}-${month}-${day}`;
}

/** Today's IST calendar date as "YYYY-MM-DD"; `now` is a parameter so tests can fix the clock. */
export function todayIstIso(now: Date = new Date()): string {
  const { year, month, day } = partsMap(IST_DATE_FORMATTER, now);
  return `${year}-${month}-${day}`;
}
