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
  CampaignLeadResponse,
  CampaignResponse,
  CampaignStatus,
  EligibilityReason,
  SequenceStatus,
} from "@/lib/campaigns/api";

/** How often the detail screen asks again while a campaign is drafting, in milliseconds. */
export const POLL_INTERVAL_MS = 5000;

/**
 * How often a campaign in review or waiting for approval (detail page) and the admin's campaign
 * list ask again, so a request or an approval shows up on the other login without a reload
 * (T-222, T-224).
 */
export const APPROVAL_POLL_INTERVAL_MS = 10_000;
export const ADMIN_LIST_REFRESH_MS = 20_000;

/** Tooltip on the rep's disabled "Request approval" button until the admin decides (T-224). */
export const WAITING_FOR_ADMIN_TEXT = "Waiting for the admin to approve or reject this lead";

/** Leads shown per page on the detail screen. */
export const LEAD_PAGE_SIZE = 50;

/** Campaign states that have a live execution monitor page (shared by the detail page and the list menu). */
export const MONITOR_STATUSES: readonly string[] = [
  "running",
  "paused",
  "pending_admin_approval",
  "completed",
];

/** Shown wherever the target date is, because the completion estimate arrives with sending (M5). */
export const PLANNED_NOTE = "planned: the completion estimate arrives with sending";

/** Readable names of the campaign states. */
export const STATUS_LABELS: Record<CampaignStatus, string> = {
  draft: "Draft",
  generating: "Generating",
  // Drafted and with the rep; "Waiting for approval" is the state with an open request (T-224).
  awaiting_review: "In review",
  waiting_for_approval: "Waiting for approval",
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
  waiting_for_approval: "Waiting for approval",
  approved: "Approved",
  // The API value stays "rejected"; the rep cancelling a lead shows as "Cancelled" (T-272).
  rejected: "Cancelled",
};

/** Readable names of every reason the eligibility service can exclude a lead for. */
export const REASON_LABELS: Record<EligibilityReason, string> = {
  opted_out: "Opted out",
  no_usable_email: "No usable email",
  replied: "Replied",
  qualified_or_handed_off: "Qualified or handed off",
  possible_duplicate: "Possible duplicate",
  cooling_off: "Cooling off",
  contact_limit: "Contact limit reached",
};

/** The label of a campaign status, or the raw value if this build does not know it. */
export function statusLabel(status: string): string {
  return STATUS_LABELS[status as CampaignStatus] ?? status;
}

/** Maps a campaign status onto semantic badge classes in globals.css. */
export function campaignStatusBadgeClass(status: string): string {
  return toneBadgeClass(campaignStatusTone(status));
}

/**
 * The colour family of a campaign status (lib/status.ts): Running and Approved are success,
 * Waiting for approval and Paused are warning, Draft and Cancelled are neutral. Values the design
 * brief does not name keep their meaning: Completed is success (finished), In review and Pending
 * admin approval are warning (a person must act), Generating is info (the system is working).
 */
export function campaignStatusTone(status: string): StatusTone {
  switch (status) {
    case "running":
    case "approved":
    case "completed":
      return "success";
    case "awaiting_review":
    case "waiting_for_approval":
    case "pending_admin_approval":
    case "paused":
      return "warning";
    case "generating":
      return "info";
    default:
      // draft, cancelled and anything this build does not know
      return "neutral";
  }
}

/** Maps a lead's eligibility/sequence status onto semantic badge classes in globals.css. */
export function leadProgressBadgeClass(lead: CampaignLeadResponse): string {
  return toneBadgeClass(leadProgressTone(lead));
}

/**
 * The colour family of a lead's row status: Approved is success, Ready and Generating are info,
 * Waiting for approval and excluded leads are warning, a cancelled lead is neutral, and a lead whose
 * email sequence needs attention or came back with changes requested is danger.
 */
export function leadProgressTone(lead: CampaignLeadResponse): StatusTone {
  if (lead.eligibility_result === "excluded") return "warning";
  if (lead.approval_state === "changes_requested") return "danger";
  if (isReadyWithIssues(lead)) return "warning";
  switch (lead.sequence_status) {
    case "approved":
      return "success";
    case "ready":
    case "generating":
      return "info";
    case "waiting_for_approval":
      return "warning";
    case "needs_attention":
      return "danger";
    default:
      // rejected (shown as Cancelled) and anything unknown
      return "neutral";
  }
}

/** The label of an exclusion reason, or the raw value if this build does not know it. */
export function reasonLabel(reason: string): string {
  return REASON_LABELS[reason as EligibilityReason] ?? reason;
}

/** The progress wording of a lead with nothing sent or drafted yet (also used by the Leads table). */
export const NOT_STARTED_LABEL = "Not started";

/** What the per-lead table shows as progress: the exclusion reason, the sequence state or "Not started". */
export function leadProgressLabel(lead: CampaignLeadResponse): string {
  if (lead.eligibility_result === "excluded") {
    return `Excluded: ${lead.exclusion_reason ? reasonLabel(lead.exclusion_reason) : "unknown reason"}`;
  }
  // The admin sent this lead back (T-224): the rep sees "Rejected" with the feedback beside it.
  if (lead.approval_state === "changes_requested" && lead.sequence_status !== "generating") {
    return "Rejected";
  }
  const ignored = (lead.ignored_count ?? 0) > 0 ? ` · ${lead.ignored_count} ignored` : "";
  if (isReadyWithIssues(lead)) return `${SEQUENCE_LABELS.needs_attention}${ignored}`;
  // T-653: a Ready lead with nothing left open reads plain "Ready"; the ignored count is only in
  // its tooltip (`leadProgressTitle`).
  if (lead.sequence_status === "ready") return SEQUENCE_LABELS.ready;
  if (lead.sequence_status) {
    return `${SEQUENCE_LABELS[lead.sequence_status] ?? lead.sequence_status}${ignored}`;
  }
  return NOT_STARTED_LABEL;
}

/** The tooltip of a Ready badge whose issues were all ignored ("1 issue ignored"), else undefined. */
export function leadProgressTitle(lead: CampaignLeadResponse): string | undefined {
  const ignored = lead.ignored_count ?? 0;
  if (lead.sequence_status !== "ready" || isReadyWithIssues(lead) || ignored === 0) return undefined;
  return `${ignored} ${ignored === 1 ? "issue" : "issues"} ignored`;
}

/**
 * True for a Ready sequence whose drafts still carry an OPEN warning or failure note.
 *
 * The badge then reads "Needs attention" (orange) so the rep looks at it, but the sequence's own
 * status stays Ready: the rep can still request approval for it. Issues that were ignored are
 * resolved (T-653): the server's `warning_count` leaves them out, so a lead whose issues were all
 * ignored is plain Ready. Display only.
 */
function isReadyWithIssues(lead: CampaignLeadResponse): boolean {
  return (
    lead.sequence_status === "ready" &&
    ((lead.warning_count ?? 0) > 0 || (lead.failure_count ?? 0) > 0)
  );
}

/** The lead-table filter; each option matches exactly one sequence status. */
export type LeadStatusFilter =
  | "all"
  | "ready"
  | "needs_attention"
  | "waiting_for_approval"
  | "generating"
  | "approved"
  | "rejected";

export const LEAD_STATUS_FILTERS: ReadonlyArray<{ value: LeadStatusFilter; label: string }> = [
  { value: "all", label: "All email sequences" },
  { value: "ready", label: "Ready" },
  { value: "needs_attention", label: "Needs attention" },
  { value: "waiting_for_approval", label: "Waiting for approval" },
  { value: "generating", label: "Generating" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Cancelled" },
];

/** Keeps the leads whose sequence is in the chosen state; "all" keeps every lead. */
export function filterLeadsByStatus(
  leads: readonly CampaignLeadResponse[],
  filter: LeadStatusFilter,
): CampaignLeadResponse[] {
  return filter === "all" ? [...leads] : leads.filter((lead) => lead.sequence_status === filter);
}

/** Lower-cases and collapses runs of spaces, so "  Ada   DOE " and "ada doe" compare equal. */
function normalizeSearchText(text: string): string {
  return text.trim().replace(/\s+/g, " ").toLowerCase();
}

/**
 * Keeps the leads whose name, title or company contains the typed text (case-insensitive, extra
 * spaces ignored); an empty query keeps every lead. Browser-side only, on the rows already loaded
 * (T-250); the approval actions never use this list.
 */
export function filterLeadsBySearch(
  leads: readonly CampaignLeadResponse[],
  query: string,
): CampaignLeadResponse[] {
  const needle = normalizeSearchText(query);
  if (needle === "") return [...leads];
  return leads.filter((lead) =>
    [lead.name, lead.title, lead.company_name].some((field) =>
      normalizeSearchText(field ?? "").includes(needle),
    ),
  );
}

/**
 * True when a lead needs a human look: its sequence needs attention or was rejected, or any of its
 * draft checks is still open (warned or failed and not ignored, D-091, T-653). Ignored issues are
 * resolved. Display only; the server decides.
 */
export function leadNeedsAttention(lead: CampaignLeadResponse): boolean {
  return (
    lead.sequence_status === "needs_attention" ||
    lead.sequence_status === "rejected" ||
    (lead.warning_count ?? 0) > 0 ||
    (lead.failure_count ?? 0) > 0
  );
}

/** Shown instead of the Schedule Sending button while any approval is still open (T-371). */
export const SCHEDULE_WAIT_TEXT = "Waiting for all lead and special approvals before scheduling";

/**
 * Display gate for "Schedule Sending" (T-371): every active lead (eligible, with a sequence) must
 * be Approved. Excluded leads are never sent. The server enforces this again on start and also
 * refuses while a pause approval is open, so this only hides a button that would fail.
 */
export function allActiveLeadsApproved(leads: readonly CampaignLeadResponse[]): boolean {
  return leads
    .filter((lead) => lead.eligibility_result !== "excluded" && lead.sequence_id)
    .every((lead) => lead.sequence_status === "approved");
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
import { toneBadgeClass, type StatusTone } from "@/lib/status";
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

/** Compares names the way the server does: ignoring surrounding spaces and letter case. */
function normalizeName(name: string): string {
  return name.trim().toLocaleLowerCase();
}

/** Whether a campaign with this name (ignoring case and surrounding spaces) already exists. */
export function isDuplicateName(name: string, existingNames: readonly string[]): boolean {
  const wanted = normalizeName(name);
  return existingNames.some((existing) => normalizeName(existing) === wanted);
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

/** What the far-right cell of a lead row shows (T-224). */
export type LeadApprovalCell = "request" | "waiting" | "asking" | "none";

/** Campaign statuses in which leads can be asked about and approved. */
const APPROVAL_FLOW_STATUSES: readonly CampaignStatus[] = [
  "awaiting_review",
  "waiting_for_approval",
  "approved",
];

/**
 * What the far-right cell of a lead row shows. The server's per-lead `approval_state` decides, so
 * both logins agree: the owning rep gets "Request approval" for a Ready lead (also one the admin
 * sent back) and the same button disabled while the admin decides; the admin sees "Asking for
 * Approval" on a lead whose request is open. Every other case shows nothing; the server enforces
 * every rule again.
 */
export function leadApprovalCell(
  lead: CampaignLeadResponse,
  campaignStatus: CampaignStatus,
  role: string,
): LeadApprovalCell {
  if (lead.eligibility_result === "excluded" || !lead.sequence_id) return "none";
  if (!APPROVAL_FLOW_STATUSES.includes(campaignStatus)) return "none";
  if (lead.approval_state === "requested") {
    if (role === "rep") return "waiting";
    return role === "admin" ? "asking" : "none";
  }
  if (role === "rep" && lead.sequence_status === "ready") return "request";
  return "none";
}

/**
 * The Status wording of a lead with an open approval request, or null for any other lead (T-243).
 *
 * Admin: "Special approval needed" for a single-lead request, "Asking for approval" for a lead
 * asked about with the whole campaign. Rep: "Special approval requested" for a single-lead request;
 * a whole-campaign request keeps the normal "Waiting for approval" (null here).
 */
export function requestStatusLabel(
  lead: CampaignLeadResponse,
  campaignStatus: CampaignStatus,
  role: string,
): string | null {
  const cell = leadApprovalCell(lead, campaignStatus, role);
  const single = lead.approval_request_scope === "lead";
  if (cell === "asking") return single ? "Special approval needed" : "Asking for approval";
  if (cell === "waiting" && single) return "Special approval requested";
  return null;
}

/**
 * True when the admin should see Approve and Reject on a lead's review page: the rep's request is
 * open, or the admin owns the campaign and the lead is Ready (no request step for an admin's own
 * campaign, T-222). The server re-checks both.
 */
export function adminCanDecideLead(
  summary: Readonly<{ approval_state: string; status: string; owner_id: string }>,
  adminId: string,
): boolean {
  if (summary.approval_state === "requested") return true;
  return summary.owner_id === adminId && summary.status === "ready";
}

/** Plain-language text for a failed request-approval, approve or reject call. */
export function describeApprovalFailure(status: number | undefined, error?: unknown): string {
  switch (status) {
    case undefined:
      return "Cannot reach the server. Please try again later.";
    case 401:
      return "Your session has ended. Sign in again.";
    case 403:
      return "Not permitted: reps request approval for their own leads, only an admin approves.";
    case 404:
      return readDetail(error) ?? "This lead or campaign no longer exists.";
    case 409:
      return readDetail(error) ?? "The campaign is not in the right state for this action.";
    case 422:
      return readDetail(error) ?? "Some values are not acceptable. Check the text and try again.";
    default:
      return "Something went wrong. Please try again.";
  }
}
