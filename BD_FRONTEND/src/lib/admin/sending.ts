/**
 * Display helpers for the admin sending screens (task M5-A9).
 *
 * Needed so the wording of limit warnings, server refusals and the test-clock offset, and the
 * cheap checks that save a round trip, live in one tested place instead of inside the components.
 * Presentation only: the server owns every rule (limit ranges, address format, clock range, real
 * sending); a check here only spares the admin an obvious mistake and is never trusted.
 */

/** Event that tells the clock banner to re-read the clock after the clock screen changed it. */
export const CLOCK_CHANGED_EVENT = "alphaleo:test-clock-changed";

/** Readable names of the limit fields, in the order the form shows them. */
export const LIMIT_FIELD_LABELS = {
  mailbox_daily_cap: "Maximum emails per sending account in one day",
  mailbox_hourly_cap: "Maximum emails per sending account in one hour",
  person_contact_limit: "Maximum emails to one contact in 30 days",
  min_gap_business_days: "Minimum days between emails to the same contact",
  company_daily_cap: "Maximum contacts emailed per company in one day",
  cooling_off_days: "Waiting period before a company can be in a new campaign (days)",
} as const;

/** One plain sentence under each limit field saying what it does (T-260). */
export const LIMIT_FIELD_HINTS: Record<keyof typeof LIMIT_FIELD_LABELS, string> = {
  mailbox_daily_cap:
    "When a sending account reaches this number, it stops sending until the next day.",
  mailbox_hourly_cap: "Spreads sending out: no sending account sends more than this in one hour.",
  person_contact_limit: "Prevents contacting the same person too often.",
  min_gap_business_days: "Counted in working days (Monday to Friday).",
  company_daily_cap: "Prevents emailing many people at the same company on one day.",
  cooling_off_days:
    "After a company is contacted, it cannot be added to another campaign until this many days have passed.",
};

export type IntLimitField = keyof typeof LIMIT_FIELD_LABELS;
export const INT_LIMIT_FIELDS = Object.keys(LIMIT_FIELD_LABELS) as IntLimitField[];

/** Readable texts of the server's limit-conflict warning codes (D-083). */
export const WARNING_LABELS: Record<string, string> = {
  contact_limit_below_sequence_length:
    "The per-contact limit is lower than the 3-email sequence, so some contacts will not receive every email.",
  min_gap_exceeds_follow_up_spacing:
    "The minimum days between emails is longer than the planned follow-up spacing, so follow-ups will be sent late.",
  hourly_cap_cannot_reach_daily_limit:
    "The hourly limit is too low to send the whole daily limit inside the sending window.",
};

/** The text of a warning code, or the raw code if this build does not know it. */
export function warningLabel(code: string): string {
  return WARNING_LABELS[code] ?? code;
}

/** What a failed save returned, read defensively from the response body. */
export type Problem = Readonly<{
  code: string | undefined;
  warnings: string[];
  problems: string[];
}>;

function textList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

/** Reads `code`, `warnings` and `problems` from an error body of unknown shape. */
export function problemOf(error: unknown): Problem {
  const body = (typeof error === "object" && error !== null ? error : {}) as Record<
    string,
    unknown
  >;
  return {
    code: typeof body.code === "string" ? body.code : undefined,
    warnings: textList(body.warnings),
    problems: textList(body.problems),
  };
}

/** Fixed sentences for the refusal codes of the sending-settings and test-clock endpoints. */
const FAILURE_BY_CODE: Record<string, string> = {
  version_conflict: "Someone else changed this. Reload to see the current values.",
  invalid_value: "A value breaks a rule.",
  address_taken: "A mailbox with that address already exists.",
  invalid_address: "That is not a valid email address.",
  invalid_owner: "The owner must be an active user.",
  mailbox_in_use: "A running or paused campaign uses this mailbox.",
  mailbox_not_found: "That mailbox no longer exists. Reload the list.",
  real_sending_active: "The clock cannot change while real sending is on.",
  offset_out_of_range: "The clock can be moved forward at most 365 days in total.",
  invalid_advance: "Advance by a positive amount.",
};

/** Plain-language text for a failed call; `status` is undefined when no answer arrived. */
export function describeAdminFailure(status: number | undefined, error: unknown): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  if (status === 401 || status === 403) return "You are not allowed to do this.";
  const { code } = problemOf(error);
  if (code && FAILURE_BY_CODE[code]) return FAILURE_BY_CODE[code];
  if (status === 404) return "This item was not found.";
  return "Something went wrong. Try again, and tell an admin if it keeps happening.";
}

/** Plain-language text for a failed read (a list or a setting that did not load). */
export function describeAdminReadFailure(status: number | undefined): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  if (status === 401 || status === 403) return "You are not allowed to see this.";
  return "Something went wrong. Try again, and tell an admin if it keeps happening.";
}

/** Parses a whole number typed into a form field; `null` for anything else (empty, 1.5, 1e3). */
export function parseWholeNumber(text: string): number | null {
  const trimmed = text.trim();
  return /^\d+$/.test(trimmed) ? Number.parseInt(trimmed, 10) : null;
}

const SECONDS_PER_MINUTE = 60;
const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_DAY = 86400;

/** "+2 days 3 hours 5 minutes" for a clock offset; "no shift" for zero. */
export function formatClockOffset(seconds: number): string {
  if (seconds <= 0) return "no shift";
  const days = Math.floor(seconds / SECONDS_PER_DAY);
  const hours = Math.floor((seconds % SECONDS_PER_DAY) / SECONDS_PER_HOUR);
  const minutes = Math.floor((seconds % SECONDS_PER_HOUR) / SECONDS_PER_MINUTE);
  const parts = [
    days ? `${days} ${days === 1 ? "day" : "days"}` : "",
    hours ? `${hours} ${hours === 1 ? "hour" : "hours"}` : "",
    minutes ? `${minutes} ${minutes === 1 ? "minute" : "minutes"}` : "",
  ].filter(Boolean);
  return `+${parts.join(" ") || "under a minute"}`;
}

/** Lowercases and trims an address typed into the test-recipient box. */
export function normalizeAddress(text: string): string {
  return text.trim().toLowerCase();
}

/**
 * Cheap check of a typed test recipient: one "@", a dotted domain, no spaces and no wildcard.
 * The server validates again; this only catches obvious typos before Save.
 */
export function looksLikeAddress(address: string): boolean {
  return /^[^\s@*]+@[^\s@*]+\.[^\s@*]+$/.test(address);
}
