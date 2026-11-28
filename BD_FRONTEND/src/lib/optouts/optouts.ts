/**
 * Display helpers for the Opt-outs screen (task M3-B1).
 *
 * Needed so the labels, filter choices and date wording of the screen live in one tested place
 * instead of inside the component. Presentation only: the server decides who may add or remove
 * an opt-out, normalizes addresses and requires a reason for a removal (D-066), so nothing here
 * checks a role or a rule.
 */
import type { OptOutSource, OptOutStatus } from "@/lib/api-client";

/** Readable names for where an opt-out came from. */
export const SOURCE_LABELS: Record<OptOutSource, string> = {
  manual: "Added by hand",
  imported: "Imported",
  reply: "Reply",
};

/** The status choices of the filter, in display order. */
export const STATUS_OPTIONS: ReadonlyArray<{ value: OptOutStatus; label: string }> = [
  { value: "active", label: "Active" },
  { value: "removed", label: "Removed" },
  { value: "all", label: "Active and removed" },
];

/** Returns the label of a source, or the raw value if the server sends one this build does not know. */
export function sourceLabel(source: string): string {
  return SOURCE_LABELS[source as OptOutSource] ?? source;
}

/** Formats a server timestamp as a UTC calendar date (YYYY-MM-DD), or a dash when missing. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "—" : date.toISOString().slice(0, 10);
}
