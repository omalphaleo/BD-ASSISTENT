"use client";

/**
 * Horizontal sub-tabs of the Admin area (task T-213), drawn by the shared Tabs component (T-262).
 *
 * Needed so the main menu keeps one "Configuration" link while Sending limits, Mailboxes,
 * Mappings and Users are reached from this row; a rep sees all but Users (T-547). Links only: the active
 * tab comes from the URL, and every rule and permission stays on the server.
 */
import { usePathname } from "next/navigation";

import PageBreadcrumb from "@/components/ui/PageBreadcrumb";
import Tabs from "@/components/ui/Tabs";
import { activeAdminTab, adminTabsFor } from "@/lib/admin/tabs";
import { useCurrentUser } from "@/lib/auth-context";

/** Renders the tab row and marks the tab of the page being shown. */
export default function AdminTabs() {
  const active = activeAdminTab(usePathname());
  const { role } = useCurrentUser();
  const tabs = adminTabsFor(role);
  const activeLabel = tabs.find((tab) => tab.id === active)?.label;
  // With no active tab (a redirecting path such as /admin) the path ends at "Configuration"
  // itself; repeating it as the last item would duplicate the label and its React key.
  const items = activeLabel
    ? [
        { label: "Settings" },
        { label: "Configuration", href: "/admin/limits" },
        { label: activeLabel },
      ]
    : [{ label: "Settings" }, { label: "Configuration" }];
  return (
    <>
      {/* Breadcrumb heading first (it is the page h1), then the tab bar. */}
      <PageBreadcrumb plain items={items} />
      <Tabs
        label="Admin sections"
        activeId={active}
        tabs={tabs.map((tab) => ({ id: tab.id, label: tab.label, href: tab.path }))}
      />
    </>
  );
}
