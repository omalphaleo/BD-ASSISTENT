/**
 * Navigation entries for the signed-in shell (task B3).
 *
 * Needed so the menu is defined in one place. The `roles` list only decides which links are
 * shown: it is a convenience, not access control. The server rejects forbidden requests
 * regardless of what the menu shows.
 */
import type { UserRole } from "./api-client";

export type NavItem = {
  label: string;
  path: string;
  /** Roles that see this link in the menu (cosmetic only). */
  roles: readonly UserRole[];
};

const ALL_ROLES: readonly UserRole[] = ["rep", "manager", "admin"];

export const NAV_ITEMS: readonly NavItem[] = [
  // M5 entry (M5-A0): the activity page starts the day; mirrors VIEW_DASHBOARD (all roles, the
  // figures are scoped by role on the server).
  { label: "Dashboard", path: "/dashboard", roles: ALL_ROLES },
  { label: "Leads", path: "/leads", roles: ALL_ROLES },
  // M2 entries (M2-0): permissions mirror IMPORT_LEADS, FIX_QUARANTINE, REVIEW_DUPLICATES and
  // MANAGE_SOURCE_PROFILES in the backend; the server still enforces them.
  { label: "Import", path: "/leads/import", roles: ALL_ROLES },
  { label: "Quarantine", path: "/leads/quarantine", roles: ALL_ROLES },
  { label: "Duplicates", path: "/leads/duplicates", roles: ["manager", "admin"] },
  // M3 entries (M3-0): Unassigned mirrors ASSIGN_LEADS (manager and admin); Opt-outs mirrors
  // VIEW_OPT_OUTS (all roles). The server still enforces both.
  { label: "Unassigned", path: "/leads/unassigned", roles: ["manager", "admin"] },
  { label: "Opt-outs", path: "/opt-outs", roles: ALL_ROLES },
  { label: "Campaigns", path: "/campaigns", roles: ALL_ROLES },
  { label: "Review", path: "/review", roles: ALL_ROLES },
  { label: "Outbox", path: "/outbox", roles: ALL_ROLES },
  // M6 entry (M6-A0): mirrors VIEW_REPLIES (all roles; a rep sees own replies, the server scopes
  // them). Simulate reply is a tab of Dev testing, not a menu entry; Reply settings has its own
  // admin entry below (M6-B5).
  { label: "Replies", path: "/replies", roles: ALL_ROLES },
  // M4 entries (M4-0): every role may view the writing settings read-only (VIEW_CONTENT_CONFIG,
  // D-113); only admins edit them, and the server enforces that. The Profiles page
  // (/content/profiles) is reached from the Voice page, so it has no menu entry of its own.
  { label: "Knowledge base", path: "/content/knowledge", roles: ALL_ROLES },
  { label: "Voice and profiles", path: "/content/voice", roles: ALL_ROLES },
  { label: "Structures", path: "/content/structures", roles: ALL_ROLES },
  { label: "Admin", path: "/admin", roles: ["admin"] },
  // T-261: Test recipients and Test clock moved out of Admin into their own menu link.
  { label: "Dev testing", path: "/dev-testing", roles: ["admin"] },
  { label: "Mappings", path: "/admin/mappings", roles: ["admin"] },
  // M5 admin entries (M5-A0): mirror MANAGE_SENDING_LIMITS and MANAGE_MAILBOXES (admin only); the server still enforces them.
  { label: "Sending limits", path: "/admin/limits", roles: ["admin"] },
  { label: "Reply settings", path: "/admin/replies", roles: ["admin"] },
  { label: "Mailboxes", path: "/admin/mailboxes", roles: ["admin"] },
  { label: "Users", path: "/users", roles: ["admin"] },
  { label: "My profile", path: "/profile", roles: ALL_ROLES },
];
