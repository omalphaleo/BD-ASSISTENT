/**
 * Sub-tab definitions of the Import area (task T-173).
 *
 * Needed so the Import screen and its three review screens share one tab list. The `roles` list
 * only decides which tabs are shown (it mirrors REVIEW_DUPLICATES and ASSIGN_LEADS: manager and
 * admin); it is not access control, the server enforces every request.
 */
import type { UserRole } from "@/lib/api-client";

export type ImportTabId = "upload" | "quarantine" | "duplicates" | "unassigned";

export type ImportTab = {
  id: ImportTabId;
  label: string;
  path: string;
  roles: readonly UserRole[];
};

const ALL_ROLES: readonly UserRole[] = ["rep", "manager", "admin"];
const REVIEW_ROLES: readonly UserRole[] = ["manager", "admin"];

export const IMPORT_TABS: readonly ImportTab[] = [
  { id: "upload", label: "Upload", path: "/leads/import", roles: ALL_ROLES },
  {
    id: "quarantine",
    label: "Quarantine",
    path: "/leads/quarantine",
    roles: ALL_ROLES,
  },
  {
    id: "duplicates",
    label: "Duplicates",
    path: "/leads/duplicates",
    roles: REVIEW_ROLES,
  },
  {
    id: "unassigned",
    label: "Unassigned",
    path: "/leads/unassigned",
    roles: REVIEW_ROLES,
  },
];

/** Tabs a role would normally see. */
export function tabsForRole(role: UserRole): ImportTab[] {
  return IMPORT_TABS.filter((tab) => tab.roles.includes(role));
}
