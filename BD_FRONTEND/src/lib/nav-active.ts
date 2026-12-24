/**
 * Menu rules for the Import, Settings and Admin areas (tasks T-173, T-180, T-213).
 *
 * Needed because Quarantine, Duplicates and Unassigned are sub-tabs of Import, "Voice and
 * profiles" and "Structures" are sub-tabs of one Settings link, and the admin screens (Mappings,
 * Sending limits, Mailboxes, Users) are tabs of one Admin link,
 * instead of separate top-level menu links: `NavBar` shows the reduced menu and keeps the parent
 * link highlighted on the sub-tab pages. Kept apart from `nav-items.ts` (the list of menu
 * entries) so that file stays as it was; the server still enforces access whatever the menu
 * shows.
 */
import type { NavItem } from "./nav-items";

export const IMPORT_PATH = "/leads/import";
export const SETTINGS_PATH = "/content/voice";
export const SETTINGS_LABEL = "Email Settings"; // the Settings menu entry is not called "Voice"
export const ADMIN_PATH = "/admin";
export const DEV_TESTING_PATH = "/dev-testing";

/** Menu entries that moved into the Admin tabs (see `lib/admin/tabs.ts`). */
export const ADMIN_SUBTAB_PATHS: readonly string[] = [
  "/admin/mappings",
  "/admin/limits",
  "/admin/mailboxes",
  "/users",
];

/** Menu entries that moved into the Import sub-tabs (see `lib/import/tabs.ts`). */
export const IMPORT_SUBTAB_PATHS: readonly string[] = [
  "/leads/quarantine",
  "/leads/duplicates",
  "/leads/unassigned",
];

/** Settings sub-tab pages (Voice & Profiles, its Profiles page, Email structures). */
export const SETTINGS_PAGE_PATHS: readonly string[] = [
  SETTINGS_PATH,
  "/content/profiles",
  "/content/structures",
];

/**
 * True when a menu item with sub-items is to be highlighted: its own page or one of its
 * sub-pages is the current one. Every such item uses this, whether or not it is a link itself.
 */
export function isGroupActive(
  activePath: string | null,
  items: readonly Pick<NavItem, "path">[],
  href?: string,
): boolean {
  return (href !== undefined && activePath === href) || items.some((item) => item.path === activePath);
}

/** True when the URL path equals `base` or is below it. */
function isUnder(pathname: string, base: string): boolean {
  return pathname === base || pathname.startsWith(`${base}/`);
}

/**
 * Builds the main menu: Import and Admin sub-tab entries are dropped, and the Voice entry
 * becomes "Settings" while the Structures entry is dropped (it is the second Settings tab).
 */
export function mainMenuItems(items: readonly NavItem[]): NavItem[] {
  return items
    .filter(
      (item) =>
        !IMPORT_SUBTAB_PATHS.includes(item.path) &&
        !ADMIN_SUBTAB_PATHS.includes(item.path) &&
        item.path !== "/content/structures",
    )
    .map((item) => (item.path === SETTINGS_PATH ? { ...item, label: SETTINGS_LABEL } : item));
}

/**
 * Returns the menu path to highlight for a URL path: the longest menu path that equals the URL
 * path or is a parent of it (so /leads/import/123 highlights Import, not Leads). Import sub-tab
 * pages count as Import, the Settings pages as Settings, and every admin page (including Users)
 * as Admin.
 */
export function activeNavPath(items: readonly Pick<NavItem, "path">[], pathname: string): string | null {
  if (IMPORT_SUBTAB_PATHS.some((path) => isUnder(pathname, path))) return IMPORT_PATH;
  if (isUnder(pathname, DEV_TESTING_PATH)) return DEV_TESTING_PATH;
  if (isUnder(pathname, ADMIN_PATH) || isUnder(pathname, "/users")) return ADMIN_PATH;
  if (SETTINGS_PAGE_PATHS.some((path) => isUnder(pathname, path))) return SETTINGS_PATH;
  let best: string | null = null;
  for (const item of items) {
    if (isUnder(pathname, item.path) && (best === null || item.path.length > best.length)) {
      best = item.path;
    }
  }
  return best;
}
