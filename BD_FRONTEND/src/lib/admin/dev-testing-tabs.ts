/**
 * Sub-tab definitions of the Dev testing area (task T-261).
 *
 * Needed so the two tools only used while testing (the test-recipient allow-list and the test
 * clock) have their own menu link next to Admin instead of sitting among the real admin
 * settings. Presentation only: the tabs are shown to admins, but the server enforces who may use
 * each tool, so hiding or showing a tab is not access control.
 */

export type DevTestingTabId = "recipients" | "clock";

export type DevTestingTab = { id: DevTestingTabId; label: string; path: string };

/** The tabs in display order; `/dev-testing` itself redirects to the first one. */
export const DEV_TESTING_TABS: readonly DevTestingTab[] = [
  { id: "recipients", label: "Test recipients", path: "/dev-testing/test-recipients" },
  { id: "clock", label: "Test clock", path: "/dev-testing/test-clock" },
];

/** Returns the tab to highlight for a URL path, or null outside the Dev testing area. */
export function activeDevTestingTab(pathname: string): DevTestingTabId | null {
  const match = DEV_TESTING_TABS.find(
    (tab) => pathname === tab.path || pathname.startsWith(`${tab.path}/`),
  );
  return match ? match.id : null;
}
