"use client";

/**
 * Horizontal sub-tabs of the Admin area (task T-213), drawn by the shared Tabs component (T-262).
 *
 * Needed so the main menu keeps one "Admin" link while Sending limits, Mailboxes,
 * Mappings and Users are reached from this row. Links only: the active
 * tab comes from the URL, and every rule and permission stays on the server.
 */
import { usePathname } from "next/navigation";

import Tabs from "@/components/ui/Tabs";
import { ADMIN_TABS, activeAdminTab } from "@/lib/admin/tabs";

/** Renders the tab row and marks the tab of the page being shown. */
export default function AdminTabs() {
  const active = activeAdminTab(usePathname());
  return (
    <Tabs
      label="Admin sections"
      activeId={active}
      tabs={ADMIN_TABS.map((tab) => ({ id: tab.id, label: tab.label, href: tab.path }))}
    />
  );
}
