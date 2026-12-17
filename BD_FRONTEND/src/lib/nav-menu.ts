/**
 * The shape of the signed-in menus: primary links, the Leads group, the admin menu, the user menu.
 *
 * Needed so the header, its drop-down menus and the narrow-screen drawer all show the same
 * entries from one place (Phase 4 of the UI overhaul). It only arranges the entries of
 * `nav-items.ts` and keeps each entry's role list, so who sees what is unchanged; hiding a link is
 * cosmetic, the server still enforces access. Routes are untouched.
 */
import type { UserRole } from "./api-client";
import { ADMIN_PATH, DEV_TESTING_PATH, SETTINGS_PATH, mainMenuItems } from "./nav-active";
import { NAV_ITEMS } from "./nav-items";

export type NavLinkItem = Readonly<{ label: string; path: string }>;

/** A primary entry: a plain link, or a link with a small menu of related pages (Leads). */
export type PrimaryEntry =
  | Readonly<{ kind: "link"; label: string; path: string }>
  | Readonly<{ kind: "group"; label: string; path: string; children: readonly NavLinkItem[] }>;

export type NavModel = Readonly<{
  primary: readonly PrimaryEntry[];
  /** Settings, Setup (was Admin; rep and admin since T-547) and Dev testing, each only for the roles that see it. */
  adminMenu: readonly NavLinkItem[];
  /** My mailboxes (rep, admin) and My profile (Sign out is added by the component, it is an action, not a page). */
  userMenu: readonly NavLinkItem[];
  /** Every visible page path, for working out which entry is active. */
  allItems: readonly NavLinkItem[];
}>;

const LEADS_PATH = "/leads";
const LEADS_GROUP_PATHS = ["/leads/import", "/opt-outs"] as const;
const PRIMARY_PATHS = [
  "/dashboard",
  LEADS_PATH,
  "/campaigns",
  "/review",
  "/outbox",
  "/replies",
  "/content/knowledge",
] as const;
const ADMIN_MENU_PATHS = [SETTINGS_PATH, ADMIN_PATH, DEV_TESTING_PATH] as const;
const USER_MENU_PATHS = ["/mailboxes", "/profile"] as const;

/** Builds the menus for a role, keeping the per-entry role lists of `nav-items.ts`. */
export function buildNavModel(role: UserRole): NavModel {
  const visible = mainMenuItems(NAV_ITEMS).filter((item) => item.roles.includes(role));
  const byPath = new Map<string, NavLinkItem>(
    visible.map((item) => [item.path, { label: item.label, path: item.path }]),
  );
  const pick = (paths: readonly string[]): NavLinkItem[] =>
    paths.flatMap((path) => byPath.get(path) ?? []);

  const primary = PRIMARY_PATHS.flatMap((path): PrimaryEntry[] => {
    const entry = byPath.get(path);
    if (!entry) return [];
    const children = path === LEADS_PATH ? pick(LEADS_GROUP_PATHS) : [];
    return children.length > 0
      ? [{ kind: "group", label: entry.label, path, children }]
      : [{ kind: "link", label: entry.label, path }];
  });

  return {
    primary,
    adminMenu: pick(ADMIN_MENU_PATHS),
    userMenu: pick(USER_MENU_PATHS),
    allItems: [...byPath.values()],
  };
}
