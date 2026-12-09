"use client";

/**
 * The sub-navigation tabs of the Leads page: All, Eligible, Not Eligible, Running Campaign.
 *
 * Needed so BD narrows the list by lead status with one click, in the same underline tab style as
 * the Settings tabs. A tab only sets the existing `lead_status` filter value (null for "All"); the
 * server decides which leads match. Also holds the tab labels, page headings and the query
 * parameter mapping (?status=...) so the page address keeps the selected tab.
 */
import type { LeadStatus } from "@/lib/search/filters";

/** Query parameter that stores the selected tab in the page address. */
export const STATUS_QUERY_PARAM = "status";

type TabDefinition = { status: LeadStatus | null; label: string; heading: string };

/** Tabs in display order; the heading is what the page title shows for each tab. */
export const LEAD_STATUS_TABS: readonly TabDefinition[] = [
  { status: null, label: "All", heading: "Leads" },
  { status: "eligible", label: "Eligible", heading: "Eligible leads" },
  { status: "not_eligible", label: "Not Eligible", heading: "Not eligible leads" },
  { status: "running_campaign", label: "Running Campaign", heading: "Leads in running campaigns" },
];

/** Returns the page heading for the selected status (null means the "All" tab). */
export function headingForStatus(status: LeadStatus | null): string {
  return LEAD_STATUS_TABS.find((tab) => tab.status === status)?.heading ?? "Leads";
}

/** Parses the `status` query value; an absent or unknown value means "All" (null). */
export function statusFromQuery(value: string | null): LeadStatus | null {
  return LEAD_STATUS_TABS.find((tab) => tab.status !== null && tab.status === value)?.status ?? null;
}

/** Renders the tab row; `active` is the current lead_status filter and `onSelect` changes it. */
export default function LeadStatusTabs({
  active,
  onSelect,
}: Readonly<{ active: LeadStatus | null; onSelect: (status: LeadStatus | null) => void }>) {
  return (
    <nav className="tabs" aria-label="Lead status">
      {LEAD_STATUS_TABS.map((tab) => (
        <button
          key={tab.label}
          type="button"
          className="tab"
          aria-current={tab.status === active ? "page" : undefined}
          onClick={() => onSelect(tab.status)}
        >
          {tab.label}
        </button>
      ))}
    </nav>
  );
}
