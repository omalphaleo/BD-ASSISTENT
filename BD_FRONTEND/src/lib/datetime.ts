/**
 * Shared India Standard Time (IST) date and timestamp formatters.
 *
 * Needed because the backend stores and returns UTC timestamps while the UI displays dates and
 * times in Asia/Kolkata (IST) consistently across screens regardless of the browser's OS zone.
 * Display format (approved T-210): "11 Dec 2026" and "11 Dec 2026, 9:52 AM IST". Only what is shown
 * changes; stored and API values stay ISO, and `todayIstIso()` still returns "YYYY-MM-DD" for inputs.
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

/** Fixed English month names, so the output never depends on the browser's locale data. */
const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12-11" parts to "11 Dec 2026" (no leading zero on the day). */
function displayDate(year: string, month: string, day: string): string {
  return `${Number(day)} ${MONTH_NAMES[Number(month) - 1]} ${year}`;
}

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

/** Formats a UTC ISO timestamp as "11 Dec 2026, 9:52 AM IST", or "—" when missing or invalid. */
export function formatDateTimeIST(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const { year, month, day, hour, minute } = partsMap(
    IST_DATE_TIME_FORMATTER,
    date,
  );
  const hour24 = Number(hour);
  const hour12 = hour24 % 12 === 0 ? 12 : hour24 % 12;
  const meridiem = hour24 < 12 ? "AM" : "PM";
  return `${displayDate(year, month, day)}, ${hour12}:${minute} ${meridiem} IST`;
}

/**
 * Formats a server timestamp as an IST calendar date ("11 Dec 2026"), or "—" when missing/invalid.
 * Bare date-only strings ("YYYY-MM-DD") are not shifted by any timezone, only re-written.
 */
export function formatDateIST(value: string | null | undefined): string {
  if (!value) return "—";
  const trimmed = value.trim();
  if (DATE_ONLY_PATTERN.test(trimmed)) {
    const [year, month, day] = trimmed.split("-");
    return displayDate(year, month, day);
  }
  const date = new Date(trimmed);
  if (Number.isNaN(date.getTime())) return "—";
  const { year, month, day } = partsMap(IST_DATE_FORMATTER, date);
  return displayDate(year, month, day);
}

/** Today's IST calendar date as "YYYY-MM-DD"; `now` is a parameter so tests can fix the clock. */
export function todayIstIso(now: Date = new Date()): string {
  const { year, month, day } = partsMap(IST_DATE_FORMATTER, now);
  return `${year}-${month}-${day}`;
}
