"use client";

/**
 * The sub-navigation tabs of the Leads page: All, Eligible, Not eligible, Running campaign.
 *
 * Needed so BD narrows the list by lead status with one click, drawn by the shared Tabs component
 * (T-262). A tab only sets the existing `lead_status` filter value (null for "All"); the
 * server decides which leads match. Also holds the tab labels, page headings and the query
 * parameter mapping (?status=...) so the page address keeps the selected tab.
 */
import Tabs from "@/components/ui/Tabs";
import type { LeadStatus } from "@/lib/search/filters";

/** Query parameter that stores the selected tab in the page address. */
export const STATUS_QUERY_PARAM = "status";

type TabDefinition = { status: LeadStatus | null; label: string; heading: string };

/** Tabs in display order; the heading is what the page title shows for each tab. */
export const LEAD_STATUS_TABS: readonly TabDefinition[] = [
  { status: null, label: "All", heading: "Leads" },
  { status: "eligible", label: "Eligible", heading: "Eligible leads" },
  { status: "not_eligible", label: "Not eligible", heading: "Not eligible leads" },
  { status: "running_campaign", label: "Running campaign", heading: "Leads in running campaigns" },
];

/** Returns the page heading for the selected status (null means the "All" tab). */
export function headingForStatus(status: LeadStatus | null): string {
  return LEAD_STATUS_TABS.find((tab) => tab.status === status)?.heading ?? "Leads";
}

/** Parses the `status` query value; an absent or unknown value means "All" (null). */
export function statusFromQuery(value: string | null): LeadStatus | null {
  return LEAD_STATUS_TABS.find((tab) => tab.status !== null && tab.status === value)?.status ?? null;
}

/**
 * Renders the tab row; `active` is the current lead_status filter and `onSelect` changes it.
 * `activeCount` (T-260) is the total the search already returned; it is shown only on the active
 * tab, so no extra search calls are made. The count is decoration: each button keeps its plain
 * label as its accessible name, and the header's live "N leads match" line announces the number.
 */
export default function LeadStatusTabs({
  active,
  onSelect,
  activeCount = null,
  className,
}: Readonly<{
  active: LeadStatus | null;
  onSelect: (status: LeadStatus | null) => void;
  activeCount?: number | null;
  /** Extra class for the bar (the Leads page sets its spacing). */
  className?: string;
}>) {
  // The "All" tab has no status; it gets the id "all" here, and `onSelect` receives null for it.
  const idOf = (status: LeadStatus | null) => status ?? "all";
  return (
    <Tabs
      look="filter"
      label="Lead status"
      activeId={idOf(active)}
      className={className}
      tabs={LEAD_STATUS_TABS.map((tab) => ({
        id: idOf(tab.status),
        label: tab.label,
        ariaLabel: tab.label,
        badge:
          tab.status === active && activeCount !== null
            ? activeCount.toLocaleString("en-US")
            : undefined,
        badgeAriaHidden: true,
      }))}
      onSelect={(id) => onSelect(LEAD_STATUS_TABS.find((tab) => idOf(tab.status) === id)?.status ?? null)}
    />
  );
}
