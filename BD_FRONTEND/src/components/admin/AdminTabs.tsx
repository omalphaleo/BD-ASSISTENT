"use client";

/**
 * Horizontal sub-tabs of the Setup area (task T-213), drawn by the shared Tabs component (T-262).
 *
 * Needed so the main menu keeps one "Setup" link while Sending limits, Mailboxes,
 * Mappings and Users are reached from this row; a rep sees all but Users (T-547). Links only: the active
 * tab comes from the URL, and every rule and permission stays on the server.
 */
import { usePathname } from "next/navigation";

import Tabs from "@/components/ui/Tabs";
import { activeAdminTab, adminTabsFor } from "@/lib/admin/tabs";
import { useCurrentUser } from "@/lib/auth-context";

/** Renders the tab row and marks the tab of the page being shown. */
export default function AdminTabs() {
  const active = activeAdminTab(usePathname());
  const { role } = useCurrentUser();
  return (
    <Tabs
      label="Setup sections"
      activeId={active}
      tabs={adminTabsFor(role).map((tab) => ({ id: tab.id, label: tab.label, href: tab.path }))}
    />
  );
}
