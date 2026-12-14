/**
 * One place that says which colour family each status belongs to (Phase 3 of the UI overhaul).
 *
 * Needed so the same meaning always looks the same: neutral (Draft, Queued, Cancelled), info
 * (Ready), warning (Waiting for approval, Special approval needed, Cooling off, Paused), success
 * (Running, Approved, Sent) and danger (Failed). The per-screen helpers keep mapping their own
 * server values to a display label and a tone, but they all turn the tone into CSS classes here, so
 * a row highlight and the badge beside it can never disagree. Display only: the server decides
 * every status; nothing here changes a value.
 */

export type StatusTone = "neutral" | "info" | "success" | "warning" | "danger";

/** Badge classes (globals.css) for each tone; "neutral" is the plain grey badge. */
const BADGE_CLASS: Record<StatusTone, string> = {
  neutral: "badge",
  info: "badge badge-info",
  success: "badge badge-ok",
  warning: "badge badge-warn",
  danger: "badge badge-danger",
};

/** Row-highlight classes (globals.css) for each tone: same colour family as the badge. */
const ROW_CLASS: Record<StatusTone, string> = {
  neutral: "row-tone-neutral",
  info: "row-tone-info",
  success: "row-tone-success",
  warning: "row-tone-warning",
  danger: "row-tone-danger",
};

/** The badge classes for a tone. */
export function toneBadgeClass(tone: StatusTone): string {
  return BADGE_CLASS[tone];
}

/** The row-highlight class for a tone. Use only where the row also states its meaning in words. */
export function toneRowClass(tone: StatusTone): string {
  return ROW_CLASS[tone];
}
