/**
 * Display helpers for the dashboard and the notification bell (task M5-A10).
 *
 * Needed so the tile wording, the reply category names, the links of the tiles, the bell's badge
 * text and the failure messages live in one tested place instead of inside the components.
 * Presentation only: the server decides which figures a role sees and counts them (D-102); the
 * browser never counts or filters anything itself.
 */
import type { DashboardResponse, ReplyCategory } from "@/lib/dashboard/api";

/** Readable names of the reply categories (D-030, D-094). */
export const REPLY_LABELS: Record<ReplyCategory, string> = {
  interested: "Interested",
  not_now: "Not now",
  not_interested: "Not interested",
  out_of_office: "Out of office",
  wrong_person: "Wrong person",
  unsubscribe: "Unsubscribe",
  unclear: "Unclear",
  unclassified: "Unclassified",
  other: "Other",
};

/** One figure of the dashboard: its label, the number, an explanation and where it leads. */
export type Tile = Readonly<{
  key: string;
  label: string;
  value: number;
  hint: string;
  /** In-app path with more detail, or undefined when there is nowhere useful to go. */
  href?: string;
  /** True for figures that ask for action (shown with a warning accent when above zero). */
  attention?: boolean;
  /** Warning text shown with the card (only when the count is above zero), never colour alone. */
  badge?: string;
  /** True when the badge also carries a warning icon (failures and overdue work). */
  badgeIcon?: boolean;
}>;

/** The label of a reply category, or the raw value if this build does not know it. */
export function replyLabel(category: string): string {
  return REPLY_LABELS[category as ReplyCategory] ?? category;
}

/** The tiles of the dashboard, in reading order, from the figures the server returned. */
export function buildTiles(data: DashboardResponse): Tile[] {
  return [
    {
      key: "sent_today",
      label: "Sent today",
      value: data.sent_today,
      hint: "Since midnight",
      href: "/outbox?status=sent",
    },
    {
      key: "sent_last_7_days",
      label: "Sent in last 7 days",
      value: data.sent_last_7_days,
      hint: "Including today",
      href: "/outbox?status=sent",
    },
    {
      key: "leads_awaiting_review",
      label: "Leads to review",
      value: data.leads_awaiting_review,
      hint: `${data.leads_needing_attention} ${data.leads_needing_attention === 1 ? "needs" : "need"} individual review`,
      href: "/review",
      attention: data.leads_awaiting_review > 0,
      badge: data.leads_awaiting_review > 0 ? "Needs review" : undefined,
    },
    {
      key: "failed_sends",
      label: "Failed sends",
      value: data.failed_sends,
      hint: "No retries left",
      href: "/outbox?status=failed",
      attention: data.failed_sends > 0,
      badge: data.failed_sends > 0 ? "Needs attention" : undefined,
      badgeIcon: data.failed_sends > 0,
    },
    {
      key: "follow_ups_past_due",
      label: "Overdue follow-ups",
      value: data.follow_ups_past_due,
      hint: "Past their planned date",
      href: "/outbox",
      attention: data.follow_ups_past_due > 0,
      badge: data.follow_ups_past_due > 0 ? "Overdue" : undefined,
      badgeIcon: data.follow_ups_past_due > 0,
    },
    // Reply tiles (M6-B7, D-102): the server counts them; the list filters below only open the
    // matching Replies view (the list has no overdue-only filter, so that tile shows open replies).
    {
      key: "replies_awaiting_handling",
      label: "Replies to handle",
      value: data.replies_awaiting_handling,
      hint: "Answer in Outlook, then mark handled",
      href: "/replies?status=open",
      attention: data.replies_awaiting_handling > 0,
      badge: data.replies_awaiting_handling > 0 ? "Needs attention" : undefined,
    },
    {
      key: "unclear_replies",
      label: "Unclear replies",
      value: data.unclear_replies,
      hint: "Need a label from you",
      href: "/replies?needs_label=1",
      attention: data.unclear_replies > 0,
      badge: data.unclear_replies > 0 ? "Needs a label" : undefined,
    },
    {
      key: "missed_reply_follow_ups",
      label: "Replies overdue",
      value: data.missed_reply_follow_ups,
      hint: "Past the same-business-day follow-up",
      href: "/replies?status=open",
      attention: data.missed_reply_follow_ups > 0,
      badge: data.missed_reply_follow_ups > 0 ? "Overdue" : undefined,
      badgeIcon: data.missed_reply_follow_ups > 0,
    },
  ];
}

/** The one-line subtitle of the page for the scope the server applied. */
export function dashboardSubtitle(scope: DashboardResponse["scope"]): string {
  return scope === "team"
    ? "Team activity across all campaigns"
    : "Your activity across your campaigns";
}

/** Total replies across categories (the page shows an empty state instead of the table while this is zero). */
export function totalReplies(data: DashboardResponse): number {
  return data.replies.reduce((sum, item) => sum + item.count, 0);
}

/** The bell's accessible name, with the unread count. */
export function bellLabel(unread: number): string {
  return unread > 0 ? `Notifications, ${unread} unread` : "Notifications";
}

/** The number on the bell's badge: capped so it never grows wider than two digits and a plus. */
export function badgeText(unread: number): string {
  return unread > 99 ? "99+" : String(unread);
}

/** A fixed, plain failure text for the dashboard and the bell (no server detail is shown). */
export function describeDashboardFailure(status: number | undefined): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  if (status === 401 || status === 403) return "You are not allowed to see this.";
  return "Something went wrong. Try again, and tell an admin if it keeps happening.";
}
