/**
 * Display helpers and URL handling for the Outbox screens (task M5-A8).
 *
 * Needed so the wording of queue statuses, steps and defer reasons, the list filters kept in the
 * address bar and the failure texts live in one tested place instead of inside the components.
 * Presentation only: the server decides who sees which message, why a message waits and what the
 * email looks like (D-081, D-083); nothing here checks a role or a rule.
 */
import { formatDateTimeIST } from "@/lib/datetime";
import { toneBadgeClass } from "@/lib/status";
import type {
  EmailStructureStep,
  OutreachMessageStatus,
} from "@/lib/outbox/api";

/** Rows per Outbox page. */
export const OUTBOX_PAGE_SIZE = 50;

/** Readable names of the queue statuses. */
export const STATUS_LABELS: Record<OutreachMessageStatus, string> = {
  planned: "Queued",
  scheduled: "Scheduled",
  held: "Paused",
  sending: "Sending",
  sent: "Sent",
  deferred: "Deferred",
  failed: "Failed",
  cancelled: "Cancelled",
};

/** Readable names of the three emails of a sequence. */
export const STEP_LABELS: Record<EmailStructureStep, string> = {
  first_email: "First email",
  follow_up_1: "Follow-up 1",
  follow_up_2: "Follow-up 2",
};

/** Readable reasons a message waits (the machine-readable codes of the scheduler and sender). */
export const DEFER_LABELS: Record<string, string> = {
  outside_window: "Outside the sending window",
  min_gap: "Minimum gap between emails",
  contact_limit: "Contact limit reached",
  company_cap: "Company daily limit",
  daily_cap: "Mailbox daily limit",
  hourly_cap: "Mailbox hourly limit",
  mailbox_not_approved: "Waiting for mailbox approval",
};

export const STATUS_OPTIONS = Object.keys(
  STATUS_LABELS,
) as OutreachMessageStatus[];
export const STEP_OPTIONS = Object.keys(STEP_LABELS) as EmailStructureStep[];

/** Statuses that still have work ahead; auto-refresh stops when none is left. */
const PENDING_STATUSES: readonly string[] = [
  "planned",
  "scheduled",
  "sending",
  "deferred",
  "held",
];

/** True while a message in this status can still change. */
export function isPendingStatus(status: string): boolean {
  return PENDING_STATUSES.includes(status);
}

/**
 * The status to show for one step cell.
 *
 * A first email that is queued (planned or scheduled) and already due is on its way out, so it
 * reads "sending"; follow-ups and waiting (deferred, held) cells keep the server's status.
 * Display only: the server's status is unchanged.
 */
export function displayStepStatus(
  step: EmailStructureStep,
  cell: Readonly<{ status: string; when?: string | null }>,
  nowMs: number = Date.now(),
): string {
  if (step !== "first_email") return cell.status;
  if (cell.status !== "planned" && cell.status !== "scheduled") return cell.status;
  const due = cell.when ? Date.parse(cell.when) : Number.NaN;
  return Number.isNaN(due) || due <= nowMs ? "sending" : cell.status;
}

/** The label of a status, or the raw value if this build does not know it. */
export function statusLabel(status: string): string {
  return STATUS_LABELS[status as OutreachMessageStatus] ?? status;
}

/** Maps an outreach message status onto semantic badge classes in globals.css. */
export function outboxStatusBadgeClass(status: string): string {
  switch (status) {
    case "sent":
      return toneBadgeClass("success");
    case "deferred":
    case "held":
      return toneBadgeClass("warning");
    case "sending":
      return toneBadgeClass("info");
    case "failed":
      return toneBadgeClass("danger");
    default:
      // planned (Queued), scheduled and cancelled
      return toneBadgeClass("neutral");
  }
}

/** The label of a step, or the raw value if this build does not know it. */
export function stepLabel(step: string): string {
  return STEP_LABELS[step as EmailStructureStep] ?? step;
}

/** The label of a defer reason, or the raw code if this build does not know it. */
export function deferLabel(reason: string): string {
  return DEFER_LABELS[reason] ?? reason;
}

/** Formats a server timestamp as "YYYY-MM-DD HH:MM IST", or a dash when missing. */
export function formatWhen(value: string | null | undefined): string {
  return formatDateTimeIST(value);
}

/** The filters of the Outbox list, as kept in the address bar. */
export type OutboxFilters = Readonly<{
  campaign?: string;
  status?: OutreachMessageStatus;
  step?: EmailStructureStep;
  dateFrom?: string;
  dateTo?: string;
  /** Zero-based page number. */
  page: number;
}>;

type Params = Readonly<Record<string, string | undefined>>;

/** Reads the filters from the address-bar parameters; unknown values are dropped. */
export function filtersFromParams(params: Params): OutboxFilters {
  const page = Number.parseInt(params.page ?? "0", 10);
  return {
    campaign: params.campaign || undefined,
    status: STATUS_OPTIONS.find((value) => value === params.status),
    step: STEP_OPTIONS.find((value) => value === params.step),
    dateFrom: /^\d{4}-\d{2}-\d{2}$/.test(params.date_from ?? "")
      ? params.date_from
      : undefined,
    dateTo: /^\d{4}-\d{2}-\d{2}$/.test(params.date_to ?? "")
      ? params.date_to
      : undefined,
    page: Number.isFinite(page) && page > 0 ? page : 0,
  };
}

/** The query string (with the leading "?", or empty) that stores the filters in the address bar. */
export function queryString(filters: OutboxFilters): string {
  const query = new URLSearchParams();
  if (filters.campaign) query.set("campaign", filters.campaign);
  if (filters.status) query.set("status", filters.status);
  if (filters.step) query.set("step", filters.step);
  if (filters.dateFrom) query.set("date_from", filters.dateFrom);
  if (filters.dateTo) query.set("date_to", filters.dateTo);
  if (filters.page > 0) query.set("page", String(filters.page));
  const text = query.toString();
  return text ? `?${text}` : "";
}

/** Plain-language text for a failed Outbox call; `status` is undefined when no answer arrived. */
export function describeOutboxFailure(status: number | undefined): string {
  if (status === undefined)
    return "Cannot reach the server. Please try again later.";
  if (status === 401 || status === 403)
    return "You are not allowed to see this.";
  if (status === 404) return "This message was not found.";
  if (status === 409)
    return "This email has not been sent yet, so there is nothing to open.";
  return "Something went wrong. Try again, and tell an admin if it keeps happening.";
}
