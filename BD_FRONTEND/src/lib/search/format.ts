/**
 * Display helpers for the Leads search screen (task M3-A3).
 *
 * Needed so names, places, badge wording, sortable columns and error messages live in one tested
 * place instead of inside the components. Presentation only: the server decides which leads
 * match, which badges apply and who may search; nothing here checks a rule or a role.
 */
import type { Badge, EligibilityReason, SearchRow, SortField } from "@/lib/api/types.gen";

/** Results per page (T-207). Must stay at or below the API's `MAX_PAGE_SIZE` (200). */
export const PAGE_SIZE = 100;

/** Page sizes offered by the pager's "Per page" dropdown (T-260); the largest is the API maximum. */
export const PAGE_SIZE_OPTIONS: readonly number[] = [25, 50, 100, 200];

/** Shown where a value is missing. */
export const EMPTY_CELL = "—";

export const BADGE_LABELS: Record<Badge, string> = {
  cooling_off: "Cooling off",
  replied: "Replied",
  possible_duplicate: "Possible duplicate",
  unverified_email: "Unverified email",
  opted_out: "Opted out",
};

/** Plain wording of each reason a lead is "Not eligible" (the eligibility rules' reasons, T-238). */
export const REASON_LABELS: Record<EligibilityReason, string> = {
  opted_out: "Opted out",
  no_usable_email: "No usable email",
  replied: "Replied",
  qualified_or_handed_off: "Qualified or handed off",
  possible_duplicate: "Possible duplicate",
  cooling_off: "Cooling off",
  contact_limit: "Contact limit reached",
};

/** One sentence on why a lead is cooling off (tooltip of the badge and legend wording). */
export const COOLING_EXPLANATION = (until?: string): string =>
  `Contacted recently, so no new email is planned${until && until !== EMPTY_CELL ? ` until ${until}` : " for now"}.`;

/** Reasons the status badges do not already show, so the Status cell can add them as text. */
export const REASONS_WITHOUT_BADGE: readonly EligibilityReason[] = [
  "no_usable_email",
  "qualified_or_handed_off",
  "contact_limit",
];

/**
 * The tooltip of a Not eligible lead: every reason, with the end date for cooling off
 * ("Cooling off until 2026-12-20"). Empty string for an eligible lead.
 */
export function ineligibleTooltip(row: SearchRow): string {
  const reasons = row.ineligible_reasons ?? [];
  if (reasons.length === 0) return "";
  const parts = reasons.map((reason) =>
    reason === "cooling_off" && row.cooling_until
      ? `${REASON_LABELS[reason]} until ${formatDate(row.cooling_until)}`
      : REASON_LABELS[reason],
  );
  return `Not eligible: ${parts.join("; ")}`;
}

/**
 * Tooltips for the badges that need explaining. A possible duplicate (same name at the same
 * company, different work email) is still eligible for outreach and resolves itself if one
 * address bounces; a manager or admin can still merge it or mark it "not a duplicate" (T-354).
 */
export const BADGE_TITLES: Partial<Record<Badge, string>> = {
  possible_duplicate:
    "Same name at the same company with a different email. Eligible for outreach; it will be merged automatically if one email bounces. A manager can still merge it or mark it not a duplicate.",
};

/** Columns the user can sort by, with their header text (the API's `SortField` values). */
export const SORTABLE_COLUMNS: ReadonlyArray<{ field: SortField; label: string }> = [
  { field: "name", label: "Name" },
  { field: "title", label: "Title" },
  { field: "company", label: "Company" },
  { field: "last_contacted_at", label: "Last contacted" },
];

/** "First Last", or just the first name when there is no last name. */
export function displayName(row: Pick<SearchRow, "first_name" | "last_name">): string {
  return [row.first_name, row.last_name].filter(Boolean).join(" ");
}

/** The person's own place, falling back to the company headquarters, as "City, State, Country". */
export function displayLocation(row: SearchRow): string {
  const own = [row.city, row.state, row.country].filter(Boolean);
  const parts = own.length > 0 ? own : [row.company?.hq_city, row.company?.hq_state, row.company?.hq_country].filter(Boolean);
  return parts.length > 0 ? parts.join(", ") : EMPTY_CELL;
}

import { formatDateIST } from "@/lib/datetime";
/** The IST date part of an ISO timestamp for the list, or a dash when never contacted. */
export function formatDate(iso: string | null): string {
  return iso ? formatDateIST(iso) : EMPTY_CELL;
}

/** The next sort order after the user clicks a header: the first click ascends, a repeat flips. */
export function nextSort(
  current: { field: SortField; direction: "asc" | "desc" },
  clicked: SortField,
): { field: SortField; direction: "asc" | "desc" } {
  if (current.field !== clicked) return { field: clicked, direction: "asc" };
  return { field: clicked, direction: current.direction === "asc" ? "desc" : "asc" };
}

/** Number of pages for `total` results (at least 1, so "page 1 of 1" shows when empty). */
export function pageCount(total: number, pageSize: number = PAGE_SIZE): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

const MESSAGE_UNREACHABLE = "The server could not be reached. Check your connection and try again.";
const MESSAGE_FORBIDDEN = "You do not have permission to search leads.";
const MESSAGE_INVALID = "These filters are not valid together. Adjust them and try again.";
const MESSAGE_GENERIC = "The search failed. Try again, and tell an admin if it keeps happening.";

/** Plain-language text for a failed search, from the HTTP status (undefined = no answer). */
export function describeSearchFailure(status: number | undefined): string {
  if (status === undefined) return MESSAGE_UNREACHABLE;
  if (status === 403) return MESSAGE_FORBIDDEN;
  if (status === 422) return MESSAGE_INVALID;
  return MESSAGE_GENERIC;
}

/**
 * What the green and amber row tints mean, for the info icon beside the lead count.
 *
 * Only the colours present in `rows` are explained (colour is never the only signal), and null
 * means no row is tinted so there is nothing to explain.
 */
export function rowColourLegend(
  rows: readonly { in_cooling_period?: boolean; active_campaign_name?: string | null }[],
): string | null {
  const hasRunning = rows.some((row) => !row.in_cooling_period && row.active_campaign_name);
  const hasCooling = rows.some((row) => row.in_cooling_period);
  if (!hasRunning && !hasCooling) return null;
  return [
    hasRunning ? "Green rows are in a running campaign." : "",
    hasCooling
      ? "Amber rows are cooling off after a recent contact: no new email is planned until the cooling period ends."
      : "",
  ]
    .filter(Boolean)
    .join(" ");
}
