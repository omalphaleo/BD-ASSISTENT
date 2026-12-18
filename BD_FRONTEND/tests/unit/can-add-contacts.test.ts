/**
 * Unit tests for canAddContacts, the rule behind both "Add contact" buttons (T-203).
 *
 * Needed so the visibility rule (owning rep, four statuses, not fully approved) cannot drift
 * between the header and the Contacts tab. Pure function, synthetic ids.
 */
import { describe, expect, it } from "vitest";

import type { CampaignStatus } from "@/lib/campaigns/api";
import { canAddContacts } from "@/lib/campaigns/can-add-contacts";

const OWNER = { id: "u1", role: "rep" };
const ALL_STATUSES: CampaignStatus[] = [
  "draft",
  "generating",
  "awaiting_review",
  "waiting_for_approval",
  "approved",
  "running",
  "paused",
  "pending_admin_approval",
  "completed",
  "cancelled",
];
const SHOWN: CampaignStatus[] = ["draft", "awaiting_review", "waiting_for_approval", "approved"];

describe("canAddContacts", () => {
  it.each(ALL_STATUSES)("owner, approvals not done, status %s: shown only in the four stages", (status) => {
    expect(canAddContacts({ status, owner: { id: "u1" } }, OWNER, false)).toBe(
      SHOWN.includes(status),
    );
  });

  it.each(ALL_STATUSES)("owner, everything approved, status %s: always hidden", (status) => {
    expect(canAddContacts({ status, owner: { id: "u1" } }, OWNER, true)).toBe(false);
  });

  it("a rep who does not own the campaign never sees it", () => {
    expect(
      canAddContacts({ status: "awaiting_review", owner: { id: "other" } }, OWNER, false),
    ).toBe(false);
  });

  it("a manager or an admin never sees it, even with the owner's id", () => {
    const campaign = { status: "awaiting_review" as const, owner: { id: "u1" } };
    expect(canAddContacts(campaign, { id: "u1", role: "manager" }, false)).toBe(false);
    expect(canAddContacts(campaign, { id: "u1", role: "admin" }, false)).toBe(false);
  });
});
