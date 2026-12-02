/**
 * Sub-tab definitions of the Admin area (task T-213).
 *
 * Needed so the admin screens (sending limits, mailboxes, test recipients, test clock, mappings
 * and users) sit inside one Admin section instead of the main menu, like Import and Settings.
 * Presentation only: the tabs are shown to admins, but the server enforces who may open each
 * screen, so hiding or showing a tab is not access control.
 */

export type AdminTabId =
  | "limits"
  | "mailboxes"
  | "recipients"
  | "clock"
  | "mappings"
  | "users";

export type AdminTab = { id: AdminTabId; label: string; path: string };

/** The tabs in display order; `/admin` itself redirects to the first one (Sending limits). */
export const ADMIN_TABS: readonly AdminTab[] = [
  { id: "limits", label: "Sending limits", path: "/admin/limits" },
  { id: "mailboxes", label: "Mailboxes", path: "/admin/mailboxes" },
  { id: "recipients", label: "Test recipients", path: "/admin/test-recipients" },
  { id: "clock", label: "Test clock", path: "/admin/test-clock" },
  { id: "mappings", label: "Mappings", path: "/admin/mappings" },
  { id: "users", label: "Users", path: "/users" },
];

/** True when the URL path equals `base` or is below it. */
function isUnder(pathname: string, base: string): boolean {
  return pathname === base || pathname.startsWith(`${base}/`);
}

/**
 * Returns the tab to highlight for a URL path, or null outside the Admin area.
 *
 * Each tab also covers the pages below its path. `/admin` and `/admin/source-profiles` only
 * redirect (to Sending limits and Mappings), so they never show a tab row of their own.
 */
export function activeAdminTab(pathname: string): AdminTabId | null {
  const match = ADMIN_TABS.find((tab) => isUnder(pathname, tab.path));
  return match ? match.id : null;
}
