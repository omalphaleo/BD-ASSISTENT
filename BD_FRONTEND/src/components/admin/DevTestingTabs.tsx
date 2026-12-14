"use client";

/**
 * Horizontal sub-tabs of the Dev testing area (task T-261), drawn by the shared Tabs component
 * (T-262).
 *
 * Needed so the main menu keeps one "Dev testing" link while Test recipients and Test clock are
 * reached from this row. Links only: the active tab comes from the URL, and every rule and
 * permission stays on the server.
 */
import { usePathname } from "next/navigation";

import Tabs from "@/components/ui/Tabs";
import { DEV_TESTING_TABS, activeDevTestingTab } from "@/lib/admin/dev-testing-tabs";

/** Renders the tab row and marks the tab of the page being shown. */
export default function DevTestingTabs() {
  const active = activeDevTestingTab(usePathname());
  return (
    <Tabs
      label="Dev testing sections"
      activeId={active}
      tabs={DEV_TESTING_TABS.map((tab) => ({ id: tab.id, label: tab.label, href: tab.path }))}
    />
  );
}
