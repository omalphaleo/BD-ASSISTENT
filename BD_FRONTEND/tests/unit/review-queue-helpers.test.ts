/**
 * Unit tests for the review display helpers (task M4-B5).
 *
 * Needed so the queue grouping, the bulk-approval checkbox rule, the "which sections changed"
 * comparison and the wording of refusals cannot regress unnoticed. Pure functions with
 * synthetic rows; no request is sent.
 */
import { describe, expect, it } from "vitest";

import type { SequenceSummary } from "@/lib/review/api";
import {
  changedSections,
  checkLabel,
  describeReviewFailure,
  groupByCampaign,
  groupSequences,
  isCleanReady,
  resultLabel,
  sectionLabel,
  skipLabel,
  statusLabel,
} from "@/lib/review/review";

function summary(overrides: Partial<SequenceSummary> = {}): SequenceSummary {
  return {
    id: "s1",
    campaign_id: "c1",
    campaign_name: "Q1 push",
    status: "ready",
    lead_name: "Ada Doe",
    lead_id: "person-1",
    lead_title: "CTO",
    company_name: "Acme",
    warning_count: 0,
    failure_count: 0,
    drafts_approved: true,
    updated_at: "2026-11-30T10:00:00Z",
    ...overrides,
  };
}

describe("groupSequences", () => {
  it("groups by status in display order and leaves out empty groups", () => {
    const groups = groupSequences([
      summary({ id: "a", status: "approved" }),
      summary({ id: "b", status: "needs_attention" }),
      summary({ id: "c", status: "ready" }),
      summary({ id: "d", status: "ready" }),
    ]);

    expect(groups.map((g) => g.label)).toEqual(["Ready", "Needs attention", "Approved"]);
    expect(groups[0].items.map((i) => i.id)).toEqual(["c", "d"]);
  });
});

describe("groupByCampaign", () => {
  it("groups by campaign then status, campaigns with Ready first, then by name", () => {
    const campaigns = groupByCampaign([
      summary({ id: "1", campaign_id: "a", campaign_name: "Alpha", status: "approved" }),
      summary({ id: "2", campaign_id: "b", campaign_name: "Beta", status: "ready" }),
      summary({ id: "3", campaign_id: "b", campaign_name: "Beta", status: "rejected" }),
      summary({ id: "4", campaign_id: "c", campaign_name: "Aardvark", status: "ready", warning_count: 1 }),
    ]);

    // Aardvark and Beta have Ready rows (by name); Alpha has none, so it is last.
    expect(campaigns.map((c) => c.campaignName)).toEqual(["Aardvark", "Beta", "Alpha"]);
    const beta = campaigns[1];
    expect(beta.total).toBe(2);
    expect(beta.groups.map((g) => g.label)).toEqual(["Ready", "Cancelled"]);
    expect(beta.count("ready")).toBe(1);
    expect(beta.count("approved")).toBe(0);
    expect(beta.hasReady).toBe(true);
    expect(campaigns[2].hasReady).toBe(false);
  });

  it("offers only clean Ready rows to a campaign's bulk approval", () => {
    const [campaign] = groupByCampaign([
      summary({ id: "clean" }),
      summary({ id: "warned", warning_count: 1 }),
      summary({ id: "failed", failure_count: 1 }),
    ]);

    expect(campaign.cleanReady.map((i) => i.id)).toEqual(["clean"]);
  });

  it("returns no campaigns for an empty queue", () => {
    expect(groupByCampaign([])).toEqual([]);
  });
});

describe("isCleanReady", () => {
  it.each([
    [{}, true],
    [{ warning_count: 1 }, false],
    [{ failure_count: 1 }, false],
    [{ status: "needs_attention" as const }, false],
    [{ status: "approved" as const }, false],
  ])("%j gives %s", (overrides, expected) => {
    expect(isCleanReady(summary(overrides))).toBe(expected);
  });
});

describe("changedSections", () => {
  const saved = { subject: "Hello", opening: "Opening text" };

  it("is empty when nothing differs, ignoring surrounding spaces", () => {
    expect(changedSections(saved, { subject: " Hello ", opening: "Opening text" })).toEqual({});
  });

  it("returns only the sections whose text changed", () => {
    expect(changedSections(saved, { subject: "Hello", opening: "Better opening" })).toEqual({
      opening: "Better opening",
    });
  });

  it("never returns a section the server did not send as editable", () => {
    expect(changedSections(saved, { ...saved, signature: "Evil" })).toEqual({});
  });
});

describe("wording", () => {
  it("names statuses, checks, results and skip reasons, and passes unknown values through", () => {
    expect(statusLabel("needs_attention")).toBe("Needs attention");
    expect(checkLabel("supported_claims")).toBe("Claims have a source");
    expect(resultLabel("failed")).toBe("Fail");
    expect(skipLabel("has_warnings_or_failures")).toMatch(/one by one/);
    expect(statusLabel("mystery")).toBe("mystery");
    expect(checkLabel("mystery")).toBe("mystery");
  });

  it("turns a section key into a label", () => {
    expect(sectionLabel("opening")).toBe("Opening");
    expect(sectionLabel("key_points")).toBe("Key points");
  });
});

describe("describeReviewFailure", () => {
  it("uses the server's fixed text for 404, 409 and 422 only", () => {
    expect(describeReviewFailure(409, { detail: "A check failed" })).toBe("A check failed");
    expect(describeReviewFailure(422, { detail: "Only the AI-written sections" })).toMatch(/AI-written/);
    expect(describeReviewFailure(500, { detail: "stack trace" })).not.toMatch(/stack trace/);
  });

  it("has a fixed message for no answer, 401 and 403", () => {
    expect(describeReviewFailure(undefined)).toMatch(/Cannot reach/);
    expect(describeReviewFailure(401)).toMatch(/Sign in/);
    expect(describeReviewFailure(403)).toMatch(/rep or an admin/);
  });
});
