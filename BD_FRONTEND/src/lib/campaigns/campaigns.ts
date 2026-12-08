/**
 * Display helpers for the campaign screens (task M4-B2).
 *
 * Needed so the wording of statuses, exclusion reasons, the sequence timing and failures lives
 * in one tested place instead of inside the components. Presentation only: the server decides
 * who may create or submit, which leads are excluded and why, and what the timing is (D-065 to
 * D-067, D-082); nothing here checks a role or a rule. The one date check is a convenience, the
 * server validates the target date again.
 */
import type {
  ApproveReadyResponse,
  CampaignLeadResponse,
  CampaignResponse,
  CampaignStatus,
  EligibilityReason,
  SequenceStatus,
} from "@/lib/campaigns/api";

/** How often the detail screen asks again while a campaign is drafting, in milliseconds. */
export const POLL_INTERVAL_MS = 5000;

/** Leads shown per page on the detail screen. */
export const LEAD_PAGE_SIZE = 50;

/** Shown wherever the target date is, because the completion estimate arrives with sending (M5). */
export const PLANNED_NOTE = "planned: the completion estimate arrives with sending";

/** Readable names of the campaign states. */
export const STATUS_LABELS: Record<CampaignStatus, string> = {
  draft: "Draft",
  generating: "Generating",
  awaiting_review: "Awaiting review",
  approved: "Approved",
  running: "Running",
  paused: "Paused",
  pending_admin_approval: "Pending admin approval",
  completed: "Completed",
  cancelled: "Cancelled",
};

/** Readable names of a lead's sequence states. */
export const SEQUENCE_LABELS: Record<SequenceStatus, string> = {
  generating: "Generating",
  ready: "Ready",
  needs_attention: "Needs attention",
  approved: "Approved",
  rejected: "Rejected",
};

/** Readable names of every reason the eligibility service can exclude a lead for. */
export const REASON_LABELS: Record<EligibilityReason, string> = {
  opted_out: "Opted out",
  no_usable_email: "No usable email",
  replied: "Replied",
  qualified_or_handed_off: "Qualified or handed off",
  possible_duplicate: "Possible duplicate",
  cooling_off: "Cooling off after a recent contact",
  contact_limit: "Contact limit reached",
};

/** The label of a campaign status, or the raw value if this build does not know it. */
export function statusLabel(status: string): string {
  return STATUS_LABELS[status as CampaignStatus] ?? status;
}

/** Maps a campaign status onto semantic badge classes in globals.css. */
export function campaignStatusBadgeClass(status: string): string {
  switch (status) {
    case "running":
    case "approved":
    case "completed":
      return "badge badge-ok";
    case "awaiting_review":
    case "generating":
    case "paused":
      return "badge badge-warn";
    case "pending_admin_approval":
      return "badge badge-pending";
    case "cancelled":
      return "badge badge-danger";
    default:
      return "badge";
  }
}

/** Maps a lead's eligibility/sequence status onto semantic badge classes in globals.css. */
export function leadProgressBadgeClass(lead: CampaignLeadResponse): string {
  if (lead.eligibility_result === "excluded") return "badge badge-warn";
  if (isReadyWithIssues(lead)) return "badge badge-warn";
  switch (lead.sequence_status) {
    case "approved":
    case "ready":
      return "badge badge-ok";
    case "generating":
      return "badge badge-info";
    case "needs_attention":
    case "rejected":
      return "badge badge-danger";
    default:
      return "badge";
  }
}

/** The label of an exclusion reason, or the raw value if this build does not know it. */
export function reasonLabel(reason: string): string {
  return REASON_LABELS[reason as EligibilityReason] ?? reason;
}

/** What the per-lead table shows as progress: the exclusion reason, the sequence state or "Not started". */
export function leadProgressLabel(lead: CampaignLeadResponse): string {
  if (lead.eligibility_result === "excluded") {
    return `Excluded: ${lead.exclusion_reason ? reasonLabel(lead.exclusion_reason) : "unknown reason"}`;
  }
  const ignored = (lead.ignored_count ?? 0) > 0 ? ` · ${lead.ignored_count} ignored` : "";
  if (isReadyWithIssues(lead)) return `${SEQUENCE_LABELS.needs_attention}${ignored}`;
  if (lead.sequence_status) {
    return `${SEQUENCE_LABELS[lead.sequence_status] ?? lead.sequence_status}${ignored}`;
  }
  return "Not started";
}

/**
 * True for a Ready sequence whose drafts carry a non-blocking warning or failure note.
 *
 * The badge then reads "Needs attention" (orange) so the rep looks at it, but the sequence's own
 * status stays Ready: it is still counted and approved by "Approve all". Display only.
 */
function isReadyWithIssues(lead: CampaignLeadResponse): boolean {
  return (
    lead.sequence_status === "ready" &&
    ((lead.warning_count ?? 0) > 0 ||
      (lead.failure_count ?? 0) > 0 ||
      (lead.ignored_count ?? 0) > 0)
  );
}

/** The confirmation after "Approve all ready": how many were approved and how many were left. */
export function describeApproveReady(result: ApproveReadyResponse): string {
  const approved = `Approved ${result.approved_count} lead${result.approved_count === 1 ? "" : "s"}`;
  if (result.skipped_count === 0) return `${approved}.`;
  return `${approved} (${result.skipped_count} left for one-by-one review).`;
}

/** The lead-table filter beside the approve button; each option matches exactly one sequence status. */
export type LeadStatusFilter =
  | "all"
  | "ready"
  | "needs_attention"
  | "generating"
  | "approved"
  | "rejected";

export const LEAD_STATUS_FILTERS: ReadonlyArray<{ value: LeadStatusFilter; label: string }> = [
  { value: "all", label: "All sequences" },
  { value: "ready", label: "Ready" },
  { value: "needs_attention", label: "Needs attention" },
  { value: "generating", label: "Generating" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
];

/** Keeps the leads whose sequence is in the chosen state; "all" keeps every lead. */
export function filterLeadsByStatus(
  leads: readonly CampaignLeadResponse[],
  filter: LeadStatusFilter,
): CampaignLeadResponse[] {
  return filter === "all" ? [...leads] : leads.filter((lead) => lead.sequence_status === filter);
}

/** The sequence ids of the leads that can be ticked: only those whose sequence is Ready. */
export function selectableReadyIds(leads: readonly CampaignLeadResponse[]): string[] {
  return leads.flatMap((lead) =>
    lead.sequence_status === "ready" && lead.sequence_id ? [lead.sequence_id] : [],
  );
}

/**
 * True when a lead needs a human look: its sequence needs attention or was rejected, or any of its
 * draft checks warned or failed ("Approve all" skips those, D-091). Display only; the server decides.
 */
export function leadNeedsAttention(lead: CampaignLeadResponse): boolean {
  return (
    lead.sequence_status === "needs_attention" ||
    lead.sequence_status === "rejected" ||
    (lead.warning_count ?? 0) > 0 ||
    (lead.failure_count ?? 0) > 0 ||
    // A check that was ignored instead of fixed keeps the lead flagged for reviewers (T-347).
    (lead.ignored_count ?? 0) > 0
  );
}

/** True while the server is still drafting, so the detail screen keeps asking for news. */
export function isDrafting(status: CampaignStatus | undefined): boolean {
  return status === "generating";
}

/** True when the leads table has anything to retry (a drafting campaign with an unfinished lead). */
export function hasUnfinishedLead(leads: readonly CampaignLeadResponse[]): boolean {
  return leads.some((lead) => lead.sequence_status === "generating");
}

import { formatDateIST, todayIstIso } from "@/lib/datetime";
/** The default timing as one sentence, read from the campaign's stored config (D-082). */
export function describeSequenceTiming(config: CampaignResponse["sequence_config"]): string {
  const first = config.follow_up_1_business_day;
  const second = config.follow_up_2_business_day;
  if (first === undefined || second === undefined) return "Default three-email sequence";
  return `First email, follow-up 1 after ${first} calendar days, follow-up 2 after ${second} calendar days (next Monday if weekend)`;
}

/** Formats a server timestamp or date as an IST calendar date (YYYY-MM-DD), or a dash when missing. */
export function formatDate(value: string | null | undefined): string {
  return formatDateIST(value);
}

/** Today's IST date as YYYY-MM-DD; `now` is a parameter so tests can fix the clock. */
export function todayIso(now: Date = new Date()): string {
  return todayIstIso(now);
}

/**
 * Checks a typed target date before it is sent: empty is fine, a past date is not.
 *
 * Returns the message to show, or null when the value can be sent. A convenience only: the server
 * rejects a past date with a 422 as well.
 */
export function targetDateError(value: string, today: string = todayIso()): string | null {
  if (value === "") return null;
  return value < today ? "The target date cannot be in the past." : null;
}

/**
 * Opens the browser's calendar for a date input (T-274).
 *
 * Browsers open it only from the small icon; calling this from the input's click makes the whole
 * box work. Does nothing where `showPicker` is missing (older browsers); the typed entry and the
 * icon still work there. Some browsers refuse it outside a user gesture or inside a frame
 * (NotAllowedError), which is harmless, so that one error is ignored.
 */
export function openDatePicker(input: HTMLInputElement): void {
  if (typeof input.showPicker !== "function") return;
  try {
    input.showPicker();
  } catch (error) {
    if (!(error instanceof DOMException && error.name === "NotAllowedError")) throw error;
  }
}

/** The longest campaign name the server accepts (the `campaigns.name` column). */
export const MAX_CAMPAIGN_NAME_LENGTH = 255;

/** Whether a typed name can be sent: not blank once trimmed and within the server's limit. */
export function isValidName(name: string): boolean {
  const trimmed = name.trim();
  return trimmed.length > 0 && trimmed.length <= MAX_CAMPAIGN_NAME_LENGTH;
}

/** Reads the server's fixed `detail` text from an error body, if there is one. */
function readDetail(error: unknown): string | null {
  if (typeof error === "object" && error !== null && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
  }
  return null;
}

/**
 * Plain-language text for a failed campaign request.
 *
 * `status` is the HTTP status, or undefined when no answer arrived. The server's fixed `detail`
 * is used for 404, 409 and 422 because it never contains lead data; anything else is a fixed
 * message, so a response body is never shown as is.
 */
export function describeCampaignFailure(status: number | undefined, error?: unknown): string {
  switch (status) {
    case undefined:
      return "Cannot reach the server. Please try again later.";
    case 401:
      return "Your session has ended. Sign in again.";
    case 403:
      return "Not permitted: only the rep who owns a campaign can create or submit it.";
    case 404:
      return readDetail(error) ?? "This campaign or segment no longer exists.";
    case 409:
      return readDetail(error) ?? "The campaign is not in the right state for this action.";
    case 422:
      return readDetail(error) ?? "Some values are not acceptable. Check the form and try again.";
    default:
      return "Something went wrong. Please try again.";
  }
}
