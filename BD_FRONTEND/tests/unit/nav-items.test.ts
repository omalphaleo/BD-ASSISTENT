/**
 * Tests for the role filter of the navigation entries (task B4).
 *
 * Needed so a change to `NAV_ITEMS` that shows the wrong links to a role is caught. The filter
 * is cosmetic only: the server enforces access whatever the menu shows.
 */
import { describe, expect, it } from "vitest";

import type { UserRole } from "@/lib/api-client";
import { NAV_ITEMS } from "@/lib/nav-items";

// M4-0: every role sees the three content entries (read-only for non-admins, D-113).
const CONTENT_LABELS = ["Knowledge base", "Voice and profiles", "Structures"];
const COMMON_LABELS = [
  "Dashboard",
  "Leads",
  "Import",
  "Quarantine",
  "Opt-outs",
  "Campaigns",
  "Review",
  "Outbox",
  "Replies",
  ...CONTENT_LABELS,
  // T-547: reps also see the Setup area (Sending limits read-only, Mailboxes, Mappings), not Users.
  "Setup",
  "Mappings",
  "Sending limits",
  "Mailboxes",
  "My mailboxes",
  "My profile",
];
// Managers also review duplicates (REVIEW_DUPLICATES: manager and admin).
const MANAGER_LABELS = [
  "Dashboard",
  "Leads",
  "Import",
  "Quarantine",
  "Duplicates",
  "Unassigned",
  "Opt-outs",
  "Campaigns",
  "Review",
  "Outbox",
  "Replies",
  ...CONTENT_LABELS,
  "My profile",
];
// Menu order matters: Admin screens and Users sit before "My profile", which is always last.
const ADMIN_LABELS = [
  "Dashboard",
  "Leads",
  "Import",
  "Quarantine",
  "Duplicates",
  "Unassigned",
  "Opt-outs",
  "Campaigns",
  "Review",
  "Outbox",
  "Replies",
  ...CONTENT_LABELS,
  "Setup",
  "Dev testing",
  "Mappings",
  "Sending limits",
  "Reply settings",
  "Mailboxes",
  "Users",
  "My mailboxes",
  "My profile",
];

/** Labels the menu would show for a role, using the same filter as `NavBar`. */
function labelsFor(role: UserRole): string[] {
  return NAV_ITEMS.filter((item) => item.roles.includes(role)).map((item) => item.label);
}

describe("NAV_ITEMS", () => {
  it("rep: sees the common links and the Setup tabs but no Users, Reply settings or Dev testing link", () => {
    expect(labelsFor("rep")).toEqual(COMMON_LABELS);
  });

  it("manager: sees the common links plus Duplicates and Unassigned, and no Setup or Users link", () => {
    expect(labelsFor("manager")).toEqual(MANAGER_LABELS);
  });

  it("admin: sees every link, including the Admin screens and Users", () => {
    expect(labelsFor("admin")).toEqual(ADMIN_LABELS);
  });
});
