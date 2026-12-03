"use client";

/**
 * Horizontal sub-tabs of the Dev testing area, in the same underline style as Admin and Settings
 * (task T-261).
 *
 * Needed so the main menu keeps one "Dev testing" link while Test recipients and Test clock are
 * reached from this row. Links only: the active tab comes from the URL, and every rule and
 * permission stays on the server.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";

import { DEV_TESTING_TABS, activeDevTestingTab } from "@/lib/admin/dev-testing-tabs";

/** Renders the tab row and marks the tab of the page being shown. */
export default function DevTestingTabs() {
  const active = activeDevTestingTab(usePathname());
  return (
    <nav className="tabs" aria-label="Dev testing sections">
      {DEV_TESTING_TABS.map((tab) => (
        <Link
          key={tab.id}
          href={tab.path}
          className="tab"
          aria-current={tab.id === active ? "page" : undefined}
        >
          {tab.label}
        </Link>
      ))}
    </nav>
  );
}
