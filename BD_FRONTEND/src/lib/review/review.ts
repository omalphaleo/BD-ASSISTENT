/**
 * Display helpers for the review screens (task M4-B5).
 *
 * Needed so the wording of statuses, checks and refusals, the grouping of the queue and the
 * "which sections did the rep change" comparison live in one tested place instead of inside the
 * components. Presentation only: the server decides who may act, which checks failed, whether a
 * lead may be approved and what the final email text is (D-086, D-090, D-091, Q-CONTENT-11,
 * T-224: the rep requests approval per lead and the admin approves each lead); nothing here
 * enforces a rule.
 */
import type { StatusTone } from "@/lib/status";
import type {
  CheckResultResponse,
  CheckStatus,
  DraftValidationStatus,
  SequenceStatus,
  SequenceSummary,
  ValidatorCheck,
} from "@/lib/review/api";

/** How often the sequence screen asks again while a sequence is being written, in milliseconds. */
export const REVIEW_POLL_INTERVAL_MS = 5000;

/** The most sequences the queue loads at once (the server's page limit). */
export const QUEUE_LIMIT = 200;

/** Sequence states in the order the queue shows them. */
export const GROUP_ORDER: readonly SequenceStatus[] = [
  "ready",
  "needs_attention",
  "waiting_for_approval",
  "generating",
  "approved",
  "rejected",
];

/** Readable names of the sequence states. */
export const STATUS_LABELS: Record<SequenceStatus, string> = {
  ready: "Ready",
  needs_attention: "Needs attention",
  waiting_for_approval: "Waiting for approval",
  generating: "Generating",
  approved: "Approved",
  // The API value stays "rejected"; the screen calls it "Cancelled" (T-272).
  rejected: "Cancelled",
};

/** Readable names of the nine automatic checks (D-086). */
export const CHECK_LABELS: Record<ValidatorCheck, string> = {
  required_sections: "Required sections and fixed parts",
  length_limits: "Length limits",
  no_placeholders: "No leftover placeholders",
  lead_identity: "Name and company match the lead",
  supported_claims: "Claims have a source",
  offerings_and_banned_phrases: "Offerings and banned phrases",
  no_links_or_attachments: "No links or attachments",
  formatting: "Style",
  opt_out_and_eligibility: "Opt-out and eligibility",
};

/** Readable names of a check result or an email's overall result. */
export const RESULT_LABELS: Record<CheckStatus | DraftValidationStatus, string> = {
  passed: "Pass",
  warning: "Warning",
  failed: "Fail",
  pending: "Not checked yet",
};

/** The label of a sequence status, or the raw value if this build does not know it. */
export function statusLabel(status: string): string {
  return STATUS_LABELS[status as SequenceStatus] ?? status;
}

/** The label of a check, or the raw value if this build does not know it. */
export function checkLabel(check: string): string {
  return CHECK_LABELS[check as ValidatorCheck] ?? check;
}

/** The label of a check result, or the raw value if this build does not know it. */
export function resultLabel(result: string): string {
  return RESULT_LABELS[result as CheckStatus | DraftValidationStatus] ?? result;
}

/** Maps a check or email validation status onto the CSS badge class tokens in globals.css. */
export function statusBadgeClass(status: string): string {
  switch (status) {
    case "passed":
      return "badge badge-ok";
    case "warning":
      return "badge badge-warn";
    case "failed":
      return "badge badge-danger";
    default:
      return "badge";
  }
}

/** Maps a sequence lifecycle status onto the CSS badge class tokens in globals.css. */
export function sequenceStatusBadgeClass(status: string): string {
  switch (status) {
    case "approved":
    case "ready":
      return "badge badge-ok";
    case "generating":
    case "waiting_for_approval":
      return "badge badge-warn";
    case "needs_attention":
    case "rejected":
      return "badge badge-danger";
    default:
      return "badge";
  }
}

/** Compact summary of an email's check results for the collapsed accordion header. */
export function summarizeChecks(checks: readonly CheckResultResponse[]): string {
  if (checks.length === 0) return "No checks yet";
  let passed = 0;
  let warnings = 0;
  let failed = 0;
  let ignored = 0;
  for (const check of checks) {
    if (check.ignored) ignored += 1; // an ignored failure no longer counts as failed (T-347)
    else if (check.status === "passed") passed += 1;
    else if (check.status === "warning") warnings += 1;
    else if (check.status === "failed") failed += 1;
  }
  if (failed === 0 && warnings === 0 && ignored === 0) {
    return `${passed}/${checks.length} passed`;
  }
  const parts: string[] = [];
  if (failed > 0) parts.push(`${failed} failed`);
  if (ignored > 0) parts.push(`${ignored} ignored`);
  if (warnings > 0) parts.push(`${warnings} warning${warnings === 1 ? "" : "s"}`);
  if (passed > 0) parts.push(`${passed} passed`);
  return parts.join(" · ");
}

/** Plain-language text for a failed scoped email AI-assist request. */
export function describeEmailAiFailure(status: number | undefined, error?: unknown): string {
  switch (status) {
    case undefined:
      return "Cannot reach the AI assistant right now. Try again in a moment.";
    case 401:
      return "Your session has ended. Sign in again.";
    case 403:
      return "Not permitted: only the campaign owner can use AI editing on this email.";
    case 404:
      return readDetail(error) ?? "This email draft no longer exists.";
    case 409:
      return readDetail(error) ?? "This email sequence cannot be edited in its current state.";
    case 422:
      return readDetail(error) ?? "Only AI-written fields of this email can be targeted.";
    case 502:
      return readDetail(error) ?? "The AI answer could not be used. Try rephrasing your prompt.";
    case 503:
      return readDetail(error) ?? "AI assistant is unavailable right now. You can edit manually.";
    default:
      return "Could not apply AI edit. Please try again.";
  }
}

/** Plain-language text for a failed "Preview as recipient" request (T-528). */
export function describePreviewFailure(status: number | undefined, error?: unknown): string {
  switch (status) {
    case undefined:
      return "Cannot reach the server. Please try again later.";
    case 401:
      return "Your session has ended. Sign in again.";
    case 404:
      return "This email no longer exists. Reload the page.";
    case 409:
      // The server's fixed message, for example "This email has no text yet".
      return readDetail(error) ?? "This email cannot be previewed yet.";
    default:
      return "Could not load the preview. Please try again.";
  }
}

/** "opening" becomes "Opening"; "key_points" becomes "Key points". */
export function sectionLabel(name: string): string {
  const spaced = name.replaceAll("_", " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/** One group of the queue. */
export type SequenceGroup = Readonly<{
  status: SequenceStatus;
  label: string;
  items: SequenceSummary[];
}>;

/** Groups the queue rows by status in display order, leaving out empty groups. */
export function groupSequences(items: readonly SequenceSummary[]): SequenceGroup[] {
  return GROUP_ORDER.map((status) => ({
    status,
    label: STATUS_LABELS[status],
    items: items.filter((item) => item.status === status),
  })).filter((group) => group.items.length > 0);
}

/** One campaign of the queue with its sequences split by status (T-275). */
export type CampaignGroup = Readonly<{
  campaignId: string;
  campaignName: string;
  total: number;
  /** Non-empty status groups of this campaign, in display order. */
  groups: SequenceGroup[];
  /** How many sequences the campaign has in a status (0 when none). */
  count: (status: SequenceStatus) => number;
  hasReady: boolean;
  /** How many sequences wait for the signed-in person (see `actionStatusesFor`). */
  actionCount: number;
}>;

/**
 * Which sequence states wait for the person's action (T-211). Display ordering only; the server
 * still decides who may do what. A rep acts on Ready and Needs attention sequences; a manager or
 * admin also acts on those waiting for approval.
 */
export function actionStatusesFor(role: string): readonly SequenceStatus[] {
  return role === "rep" ? ["ready", "needs_attention"] : ["waiting_for_approval", "ready", "needs_attention"];
}

/**
 * Groups the queue rows by campaign, then by status inside each campaign (T-275, T-211).
 *
 * Campaigns with sequences waiting for the person (`actionStatuses`, default Ready) come first,
 * the one with most waiting first; ties and the rest are sorted by campaign name. Only campaigns
 * that have at least one sequence in `items` appear, because the queue endpoint returns
 * sequences, not campaigns.
 */
export function groupByCampaign(
  items: readonly SequenceSummary[],
  actionStatuses: readonly SequenceStatus[] = ["ready"],
): CampaignGroup[] {
  const byCampaign = new Map<string, SequenceSummary[]>();
  for (const item of items) {
    const list = byCampaign.get(item.campaign_id);
    if (list) list.push(item);
    else byCampaign.set(item.campaign_id, [item]);
  }
  const campaigns = [...byCampaign.entries()].map(([campaignId, rows]): CampaignGroup => {
    const groups = groupSequences(rows);
    return {
      campaignId,
      campaignName: rows[0].campaign_name,
      total: rows.length,
      groups,
      count: (status) => rows.filter((row) => row.status === status).length,
      hasReady: rows.some((row) => row.status === "ready"),
      actionCount: rows.filter((row) => actionStatuses.includes(row.status)).length,
    };
  });
  return campaigns.sort(
    (a, b) =>
      Number(b.actionCount > 0) - Number(a.actionCount > 0) ||
      b.actionCount - a.actionCount ||
      a.campaignName.localeCompare(b.campaignName),
  );
}

/** The shared colour family of a sequence status (see lib/status.ts); display only. */
export const SEQUENCE_TONES: Record<SequenceStatus, StatusTone> = {
  ready: "info",
  needs_attention: "danger",
  waiting_for_approval: "warning",
  generating: "neutral",
  approved: "success",
  rejected: "neutral",
};

/** True when the row matches the search text in its campaign name, lead name or company (case-insensitive). */
export function matchesQuery(item: SequenceSummary, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (needle === "") return true;
  return [item.campaign_name, item.lead_name, item.company_name ?? ""].some((text) =>
    text.toLowerCase().includes(needle),
  );
}

/** What the Checks cell shows: a headline, optional details and the colour family. */
export type ChecksSummary = Readonly<{ text: string; detail?: string; tone: StatusTone }>;

/**
 * The Checks cell of a sequence row: "All checks passed", or the number of issues (failed
 * checks plus warnings) with the split as the detail. A sequence still being written has not been
 * checked yet, so it never claims a pass.
 */
export function summarizeSequenceChecks(item: SequenceSummary): ChecksSummary {
  if (item.status === "generating") return { text: "Not checked yet", tone: "neutral" };
  const issues = item.failure_count + item.warning_count;
  if (issues === 0) return { text: "All checks passed", tone: "success" };
  const parts: string[] = [];
  if (item.failure_count > 0) parts.push(`${item.failure_count} failed`);
  if (item.warning_count > 0) parts.push(`${item.warning_count} warning${item.warning_count === 1 ? "" : "s"}`);
  if ((item.ignored_count ?? 0) > 0) parts.push(`${item.ignored_count} ignored`);
  return {
    text: `${issues} issue${issues === 1 ? "" : "s"}`,
    detail: parts.join(" · "),
    tone: item.failure_count > 0 ? "danger" : "warning",
  };
}

/**
 * The sections whose text differs from the saved text, ready to send as an edit.
 *
 * Returns an empty object when nothing changed (the Save button stays off). Only sections the
 * server sent as AI sections are compared, so a fixed section can never be added from here.
 */
export function changedSections(
  saved: Readonly<Record<string, string>>,
  edited: Readonly<Record<string, string>>,
): Record<string, string> {
  const changed: Record<string, string> = {};
  for (const name of Object.keys(saved)) {
    const text = edited[name];
    if (text !== undefined && text.trim() !== saved[name].trim()) changed[name] = text;
  }
  return changed;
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
 * Plain-language text for a failed review request.
 *
 * `status` is the HTTP status, or undefined when no answer arrived. The server's fixed `detail`
 * is used for 404, 409 and 422 because it never contains email text or lead data; anything else
 * is a fixed message, so a response body is never shown as is.
 */
export function describeReviewFailure(status: number | undefined, error?: unknown): string {
  switch (status) {
    case undefined:
      return "Cannot reach the server. Please try again later.";
    case 401:
      return "Your session has ended. Sign in again.";
    case 403:
      return "Not permitted: only the campaign's rep or an admin can change its emails.";
    case 404:
      return readDetail(error) ?? "This email sequence no longer exists.";
    case 409:
      return readDetail(error) ?? "The email sequence is not in the right state for this action.";
    case 422:
      return readDetail(error) ?? "Some values are not acceptable. Check the text and try again.";
    default:
      return "Something went wrong. Please try again.";
  }
}
