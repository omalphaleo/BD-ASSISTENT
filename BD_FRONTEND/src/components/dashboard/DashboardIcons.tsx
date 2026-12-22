/**
 * The small line icons of the Dashboard page (KPI cards and the Refresh button).
 *
 * Needed because the shared NavIcons only cover navigation pages; the Dashboard cards each carry a
 * soft-tinted icon. They are decorative (aria-hidden) and take their colour from `currentColor`,
 * so the tint comes from the page's tokens. Used by Dashboard.tsx only. Every KPI key the
dashboard figures can return needs an entry here (a missing one draws an empty circle).
 */
import type { ReactNode } from "react";

/** The icon keys, one per KPI card plus the Refresh button. */
export type DashboardIconKey =
  | "sent_today"
  | "sent_last_7_days"
  | "leads_awaiting_review"
  | "failed_sends"
  | "follow_ups_past_due"
  | "replies_awaiting_handling"
  | "unclear_replies"
  | "missed_reply_follow_ups"
  | "refresh";

const PATHS: Record<DashboardIconKey, ReactNode> = {
  sent_today: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="m3.5 7 8.5 6 8.5-6" />
    </>
  ),
  sent_last_7_days: (
    <>
      <rect x="3.5" y="5" width="17" height="15" rx="2" />
      <path d="M3.5 10h17M8 3v4M16 3v4" />
    </>
  ),
  leads_awaiting_review: (
    <>
      <rect x="5" y="4.5" width="14" height="16" rx="2" />
      <path d="M9 4.5h6v2H9zM9 13l2 2 4-4" />
    </>
  ),
  failed_sends: <path d="M21 3 10.5 13.5M21 3l-6.5 18-4-7.5L3 9.5 21 3Z" />,
  follow_ups_past_due: (
    <>
      <path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1L3.5 8.5" />
      <path d="M3.5 4v4.5H8M12 8v4.5l3 2" />
    </>
  ),
  // T-652: the three reply cards (they had no entry, so their circle was empty).
  replies_awaiting_handling: <path d="M9 14 4 9l5-5M4 9h10a6 6 0 0 1 6 6v3" />,
  unclear_replies: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7M12 17h.01" />
    </>
  ),
  missed_reply_follow_ups: (
    <>
      <circle cx="11" cy="13" r="8" />
      <path d="M11 9v4l2.5 1.5M19 3v4M19 9.5h.01" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 11a8 8 0 0 0-14.3-4.5L4 8.5M4 4v4.5h4.5" />
      <path d="M4 13a8 8 0 0 0 14.3 4.5L20 15.5M20 20v-4.5h-4.5" />
    </>
  ),
};

/** Renders the icon for `name` at `size` pixels. */
export default function DashboardIcon({ name, size = 22 }: Readonly<{ name: DashboardIconKey; size?: number }>) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {PATHS[name]}
    </svg>
  );
}
