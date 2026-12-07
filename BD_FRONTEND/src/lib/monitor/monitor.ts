/**
 * Display helpers for the campaign execution monitor.
 *
 * Needed so the wording, tab list, badge colours, countdown arithmetic and failure messages live
 * in one tested place instead of inside the components. Presentation only: the server decides
 * which buttons are allowed (`actions` in the monitor response), when an edit needs approval and
 * what may be resumed; nothing here checks a role or a rule. The server's fixed `code` picks the
 * sentence; no server text is shown raw.
 */
import type { QueueFilter } from "@/lib/monitor/api";

/** Polling interval while the campaign is running (the 25-30 s gap makes 3 s plenty live). */
export const RUNNING_POLL_MS = 3000;
/** Faster polling while an email is being sent, so its row turns Sent as soon as it is done. */
export const SENDING_POLL_MS = 1000;
/** How far ahead of the server clock a scheduled email already counts as "about to send". */
export const SENDING_LOOKAHEAD_MS = 3000;
/** Polling interval in every other state, where little changes without a user action. */
export const IDLE_POLL_MS = 10000;
/** Rows per page of the job queue. */
export const QUEUE_PAGE_SIZE = 50;

/** The tabs of the job queue, in display order. */
export const QUEUE_TABS: ReadonlyArray<
  Readonly<{ value: QueueFilter; label: string }>
> = [
  { value: "all", label: "All" },
  { value: "sent", label: "Sent" },
  { value: "queued", label: "Queued" },
  { value: "paused", label: "Paused" },
  { value: "failed", label: "Failed" },
];

/** The monitor states with a distinct banner and badge; others fall back to the raw value. */
const STATUS_LABELS: Record<string, string> = {
  running: "Running",
  paused: "Paused",
  pending_admin_approval: "Pending Admin Approval",
  completed: "Completed",
  cancelled: "Cancelled",
  approved: "Approved",
};

/** The label of a campaign status. */
export function monitorStatusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

/** A modifier class per campaign state; each has its own colour in light and dark themes. */
export function monitorStatusClass(status: string): string {
  switch (status) {
    case "running":
      return "monitor-state-running";
    case "paused":
      return "monitor-state-paused";
    case "pending_admin_approval":
      return "monitor-state-pending";
    case "completed":
      return "monitor-state-completed";
    default:
      return "monitor-state-other";
  }
}

/** Readable names of the queue statuses (the Paused tab is "held" on the server). */
const MESSAGE_LABELS: Record<string, string> = {
  planned: "Queued",
  scheduled: "Queued",
  sending: "Sending",
  deferred: "Waiting",
  held: "Paused",
  sent: "Sent",
  failed: "Failed",
  cancelled: "Cancelled",
};

type StatusRow = Readonly<{ status: string; when?: string | null }>;

/**
 * The status to show for a queue row.
 *
 * A "scheduled" email whose send time has come was handed to the sender, so it reads "sending"
 * instead of "queued". Display only: the server's status is unchanged and the next refresh
 * brings the final one (sent or failed). `serverNowMs` is the server's clock, not the browser's.
 */
export function displayStatus(row: StatusRow, serverNowMs: number): string {
  if (row.status !== "scheduled") return row.status;
  const due = row.when ? Date.parse(row.when) : Number.NaN;
  return !Number.isNaN(due) && due <= serverNowMs ? "sending" : row.status;
}

/** True when some row is being sent or about to be, so the screen should refresh faster. */
export function hasSendingRows(
  rows: ReadonlyArray<StatusRow>,
  serverNowMs: number,
): boolean {
  return rows.some(
    (row) =>
      displayStatus(row, serverNowMs + SENDING_LOOKAHEAD_MS) === "sending",
  );
}

/** The label of a queue row's status. */
export function messageStatusLabel(status: string): string {
  return MESSAGE_LABELS[status] ?? status;
}

/** Badge class of a queue row's status, reusing the shared semantic badge colours. */
export function messageBadgeClass(status: string): string {
  switch (status) {
    case "sent":
      return "badge badge-ok";
    case "held":
    case "deferred":
      return "badge badge-warn";
    case "failed":
      return "badge badge-danger";
    case "sending":
    case "scheduled":
      return "badge badge-info";
    default:
      return "badge";
  }
}

/** Readable names of the audit actions in the activity log. */
const ACTIVITY_LABELS: Record<string, string> = {
  "campaign.started": "Campaign started",
  "campaign.paused": "Campaign paused",
  "campaign.resumed": "Campaign resumed",
  "campaign.message_edited": "Unsent email edited",
  "campaign.changes_approved": "Changes approved by admin",
};

/** The label of an audit action, or the raw action if this build does not know it. */
export function activityLabel(action: string): string {
  return ACTIVITY_LABELS[action] ?? action;
}

/**
 * Whole seconds until the next send, or null when nothing is scheduled.
 *
 * The browser clock may be wrong, so the server's `server_now` (read at `receivedAtMs`) fixes
 * the offset: remaining = nextSendAt - (nowMs + (serverNow - receivedAtMs)). Never negative.
 */
export function secondsUntilNext(
  nextSendAt: string | null | undefined,
  serverNow: string,
  receivedAtMs: number,
  nowMs: number,
): number | null {
  if (!nextSendAt) return null;
  const next = Date.parse(nextSendAt);
  const server = Date.parse(serverNow);
  if (Number.isNaN(next) || Number.isNaN(server)) return null;
  const estimatedServerNow = server + (nowMs - receivedAtMs);
  return Math.max(0, Math.ceil((next - estimatedServerNow) / 1000));
}

/** The line under the status badge: the countdown, or why there is none. */
export function countdownText(
  status: string,
  seconds: number | null,
  warmingUp = false,
): string {
  if (status !== "running") return "Sending is not active.";
  if (seconds === null) return "Waiting for the next scheduler pass…";
  if (seconds === 0) return "Sending the next email now…";
  if (warmingUp)
    return `Starting sending window — first email sends in ${seconds}s…`;
  return `Next email sending in ${seconds}s…`;
}

/** Percentage of the queue that is sent (0 when nothing is queued yet). */
export function percentSent(sent: number, total: number): number {
  return total === 0 ? 0 : Math.round((sent / total) * 100);
}

type FailureBody = Readonly<{ code?: string }>;

/** Plain-language text for a refused or failed monitor action or read. */
export function describeMonitorFailure(
  status: number | undefined,
  error: unknown,
): string {
  if (status === undefined)
    return "Cannot reach the server. Please try again later.";
  if (status === 403) return "You are not allowed to do this.";
  if (status === 404) return "This campaign or email was not found.";
  const body = (
    typeof error === "object" && error !== null ? error : {}
  ) as FailureBody;
  switch (body.code) {
    case "approval_pending":
      return "An admin must approve the changes before the campaign can resume.";
    case "message_not_editable":
      return "Only an unsent, paused email can be edited.";
    case "campaign_state":
      return "The campaign is not in a state that allows this. The page has been refreshed.";
    default:
      return "Something went wrong. Try again, and tell an admin if it keeps happening.";
  }
}
