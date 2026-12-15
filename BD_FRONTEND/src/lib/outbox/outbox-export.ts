/**
 * CSV export of the Outbox rows currently on screen (T-253).
 *
 * Needed because the Outbox has no export endpoint: the "Export" button saves the page of rows the
 * user is looking at (after the Outbox filters and the recipient search) as a CSV file. Every
 * cell that starts with = + - @ tab or CR is prefixed with an apostrophe so a spreadsheet never
 * runs it as a formula (CLAUDE.md: CSV exports neutralise formula injection). No data is fetched
 * or invented here; it only formats the rows the screen already holds.
 */
import type { OutboxItem } from "@/lib/outbox/api";
import { deferLabel, formatWhen, statusLabel, stepLabel } from "@/lib/outbox/outbox";

const HEADER = [
  "Recipient",
  "Email",
  "Campaign",
  "Step",
  "Status",
  "Scheduled / Sent at",
  "Hold reason",
  "Attempts",
] as const;

/** One CSV cell: formula-neutralised, quoted when it holds a comma, quote or line break. */
export function csvCell(value: string): string {
  const safe = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
  return /[",\r\n]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
}

/** The CSV text for these rows, header first. */
export function outboxCsv(items: readonly OutboxItem[]): string {
  const lines = items.map((item) =>
    [
      item.recipient_name,
      item.recipient_address,
      item.campaign_name,
      stepLabel(item.step),
      statusLabel(item.status),
      formatWhen(item.sent_at ?? item.scheduled_for ?? item.planned_for),
      item.defer_reason ? deferLabel(item.defer_reason) : "",
      String(item.attempts),
    ]
      .map(csvCell)
      .join(","),
  );
  return [HEADER.join(","), ...lines].join("\r\n");
}

/** Saves the rows as `outbox.csv` through a temporary link. */
export function downloadOutboxCsv(items: readonly OutboxItem[]): void {
  const blob = new Blob([outboxCsv(items)], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "outbox.csv";
  link.click();
  URL.revokeObjectURL(url);
}
