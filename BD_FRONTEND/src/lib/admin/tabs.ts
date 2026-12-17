/**
 * Sub-tab definitions of the Setup area (task T-213, roles added in T-547).
 *
 * Needed so the sending-limit, mailbox, mapping and user screens sit inside one section instead
 * of the main menu, like Import and Settings, and so each role is shown only the tabs it may use:
 * reps see Sending limits (read-only), Mailboxes and Mappings; Users is admin only.
 * Presentation only: the server enforces who may open each screen, so hiding or showing a tab is
 * not access control.
 */
import type { UserRole } from "@/lib/api-client";

export type AdminTabId =
  | "limits"
  | "mailboxes"
  | "mappings"
  | "users";

export type AdminTab = {
  id: AdminTabId;
  label: string;
  path: string;
  /** Roles that see the tab (cosmetic only). */
  roles: readonly UserRole[];
};

const REP_AND_ADMIN: readonly UserRole[] = ["rep", "admin"];

/** The tabs in display order; `/admin` itself redirects to the first one (Sending limits). */
export const ADMIN_TABS: readonly AdminTab[] = [
  { id: "limits", label: "Sending limits", path: "/admin/limits", roles: REP_AND_ADMIN },
  { id: "mailboxes", label: "Mailboxes", path: "/admin/mailboxes", roles: REP_AND_ADMIN },
  { id: "mappings", label: "Mappings", path: "/admin/mappings", roles: REP_AND_ADMIN },
  // Users stays admin only; its screen is not being extended for now (T-547).
  { id: "users", label: "Users", path: "/users", roles: ["admin"] },
];

/** The tabs a role is shown, in display order. */
export function adminTabsFor(role: UserRole): readonly AdminTab[] {
  return ADMIN_TABS.filter((tab) => tab.roles.includes(role));
}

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
