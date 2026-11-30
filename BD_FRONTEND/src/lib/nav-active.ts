/**
 * Menu rules for the Import and Settings areas (tasks T-173, T-180).
 *
 * Needed because Quarantine, Duplicates and Unassigned are sub-tabs of Import, and "Voice and
 * profiles" and "Structures" are sub-tabs of one Settings link, instead of separate top-level
 * menu links: `NavBar` shows the reduced menu and keeps the parent link highlighted on the
 * sub-tab pages. Kept apart from `nav-items.ts` (the list of menu entries) so that file stays as
 * it was; the server still enforces access whatever the menu shows.
 */
import type { NavItem } from "./nav-items";

export const IMPORT_PATH = "/leads/import";
export const SETTINGS_PATH = "/content/voice";
export const SETTINGS_LABEL = "Settings";

/** Menu entries that moved into the Import sub-tabs (see `lib/import/tabs.ts`). */
export const IMPORT_SUBTAB_PATHS: readonly string[] = [
  "/leads/quarantine",
  "/leads/duplicates",
  "/leads/unassigned",
];

/** Settings sub-tab pages (Voice & Profiles, its Profiles page, Email Structures). */
export const SETTINGS_PAGE_PATHS: readonly string[] = [
  SETTINGS_PATH,
  "/content/profiles",
  "/content/structures",
];

/** True when the URL path equals `base` or is below it. */
function isUnder(pathname: string, base: string): boolean {
  return pathname === base || pathname.startsWith(`${base}/`);
}

/**
 * Builds the main menu: Import sub-tab entries are dropped, and the Voice entry becomes
 * "Settings" while the Structures entry is dropped (it is the second Settings tab).
 */
export function mainMenuItems(items: readonly NavItem[]): NavItem[] {
  return items
    .filter(
      (item) => !IMPORT_SUBTAB_PATHS.includes(item.path) && item.path !== "/content/structures",
    )
    .map((item) => (item.path === SETTINGS_PATH ? { ...item, label: SETTINGS_LABEL } : item));
}

/**
 * Returns the menu path to highlight for a URL path: the longest menu path that equals the URL
 * path or is a parent of it (so /leads/import/123 highlights Import, not Leads). Import sub-tab
 * pages count as Import and the Settings pages as Settings.
 */
export function activeNavPath(items: readonly NavItem[], pathname: string): string | null {
  if (IMPORT_SUBTAB_PATHS.some((path) => isUnder(pathname, path))) return IMPORT_PATH;
  if (SETTINGS_PAGE_PATHS.some((path) => isUnder(pathname, path))) return SETTINGS_PATH;
  let best: string | null = null;
  for (const item of items) {
    if (isUnder(pathname, item.path) && (best === null || item.path.length > best.length)) {
      best = item.path;
    }
  }
  return best;
}
