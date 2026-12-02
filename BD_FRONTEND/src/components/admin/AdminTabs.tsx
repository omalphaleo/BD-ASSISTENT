"use client";

/**
 * Horizontal sub-tabs of the Admin area, in the same underline style as Import and Settings
 * (task T-213).
 *
 * Needed so the main menu keeps one "Admin" link while Sending limits, Mailboxes, Test
 * recipients, Test clock, Mappings and Users are reached from this row. Links only: the active
 * tab comes from the URL, and every rule and permission stays on the server.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";

import { ADMIN_TABS, activeAdminTab } from "@/lib/admin/tabs";

/** Renders the tab row and marks the tab of the page being shown. */
export default function AdminTabs() {
  const active = activeAdminTab(usePathname());
  return (
    <nav className="tabs" aria-label="Admin sections">
      {ADMIN_TABS.map((tab) => (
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
