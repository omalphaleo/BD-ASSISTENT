/**
 * Display helpers for the campaign operation panel (task M5-A8).
 *
 * Needed so the wording of the Start, Pause and Resume results and refusals, the estimate
 * warnings and the results download live in one tested place instead of inside the components.
 * Presentation only: the server decides who may operate a campaign, which leads are planned, why
 * one is skipped and when the campaign can finish (D-015, D-082, D-083); nothing here checks a
 * rule or a role. The server's fixed `code` picks the sentence; no server text is shown raw.
 */
import { fileNameFrom } from "@/lib/search/export";

/** Campaign states in which the panel has something to show (nothing is queued before approval). */
export const PANEL_STATUSES: readonly string[] = [
  "approved",
  "running",
  "paused",
  "pending_admin_approval",
  "completed",
];

/** Campaign states in which the completion estimate exists on the server. */
export const ESTIMATE_STATUSES: readonly string[] = [
  "approved",
  "running",
  "paused",
  "pending_admin_approval",
];

/** Rows per page of the per-lead status table and of the history table. */
export const PANEL_PAGE_SIZE = 50;

const MESSAGE_UNREACHABLE = "Cannot reach the server. Please try again later.";
const MESSAGE_GENERIC =
  "Something went wrong. Try again, and tell an admin if it keeps happening.";

/** Readable names of the reasons a lead is skipped when sending starts. */
const SKIP_LABELS: Record<string, string> = {
  ineligible: "an eligibility block",
  no_usable_email: "no usable work email",
  incomplete_sequence: "an incomplete email sequence",
};

/** Readable texts of the estimate warning codes (the D-029 one-week flag is shown, not hidden). */
const WARNING_LABELS: Record<string, string> = {
  target_not_met:
    "The target completion date cannot be met under the current limits.",
  one_week_target_unreachable:
    "The sequence spans more than 7 calendar days after the first email, so a one-week " +
    "campaign (D-029) cannot be reached.",
};

/** Readable texts of the estimate assumption codes; they are always shown beside the dates. */
const ASSUMPTION_LABELS: Record<string, string> = {
  ignores_other_campaigns_load:
    "Other campaigns' queued emails are not counted.",
  uses_default_time_zone:
    "Business days are counted in the default sending time zone.",
};

/** The sentence of an estimate warning code, or the code itself if this build does not know it. */
export function warningLabel(code: string): string {
  return WARNING_LABELS[code] ?? code;
}

/** The sentence of an estimate assumption code, or the code itself if this build does not know it. */
export function assumptionLabel(code: string): string {
  return ASSUMPTION_LABELS[code] ?? code;
}

/** Turns the skipped-by-reason counts into one sentence, or an empty string when none. */
export function describeSkipped(
  skipped: Readonly<Record<string, number>> | undefined,
): string {
  const parts = Object.entries(skipped ?? {})
    .filter(([, count]) => count > 0)
    .map(
      ([reason, count]) =>
        `${count} with ${SKIP_LABELS[reason] ?? reason.replaceAll("_", " ")}`,
    );
  return parts.length ? `Skipped: ${parts.join(", ")}.` : "";
}

/** The fixed error body of the control routes. */
type ControlError = Readonly<{
  code?: string;
  skipped?: Record<string, number>;
}>;

/** Plain-language text for a refused or failed Start, Pause or Resume. */
export function describeControlFailure(
  status: number | undefined,
  error: unknown,
): string {
  if (status === undefined) return MESSAGE_UNREACHABLE;
  if (status === 403) return "Only the rep who owns this campaign can do this.";
  if (status === 404) return "This campaign was not found.";
  const body = (
    typeof error === "object" && error !== null ? error : {}
  ) as ControlError;
  switch (body.code) {
    case "campaign_state":
      return "The campaign is not in a state that allows this. Reload the page to see its current state.";
    case "settings_override_blocked":
      return "Waiting for Admin approval on custom campaign settings.";
    case "no_mailbox":
      return "The campaign has no active mailbox to send from. Ask an admin to set one up.";
    case "ambiguous_mailbox":
      return "More than one mailbox could send this campaign. Ask an admin which one to use.";
    case "no_plannable_leads":
      return `No lead can be sent to. ${describeSkipped(body.skipped)}`.trim();
    default:
      return MESSAGE_GENERIC;
  }
}

/** Plain-language text for a failed read (estimate, status, history). */
export function describeReadFailure(status: number | undefined): string {
  if (status === undefined) return MESSAGE_UNREACHABLE;
  if (status === 403 || status === 404)
    return "This information is not available to you.";
  return MESSAGE_GENERIC;
}

/** Plain-language text for a failed results download. */
export function describeDownloadFailure(
  status: number | undefined,
  error: unknown,
): string {
  if (status === undefined) return MESSAGE_UNREACHABLE;
  if (status === 403 || status === 404)
    return "You are not allowed to download these results.";
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  if (status === 422 && typeof detail === "string" && detail) return detail;
  return "The download failed. Try again, and tell an admin if it keeps happening.";
}

/** The shape of a generated-client result for a call made with `parseAs: "blob"`. */
type BlobResult = Readonly<{
  data?: unknown;
  error?: unknown;
  response?: Response;
}>;

/**
 * Saves the CSV of a finished download call, or returns the message to show.
 *
 * Returns:
 *   null when the file was handed to the browser, otherwise the error text.
 */
export function saveResultsCsv(result: BlobResult): string | null {
  if (!(result.data instanceof Blob)) {
    return describeDownloadFailure(result.response?.status, result.error);
  }
  const url = URL.createObjectURL(result.data);
  const link = document.createElement("a");
  link.href = url;
  link.download = fileNameFrom(
    result.response?.headers.get("content-disposition"),
  );
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  return null;
}
