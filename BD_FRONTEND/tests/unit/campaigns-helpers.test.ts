/**
 * Unit tests for the campaign display helpers (task M4-B2).
 *
 * Needed so the wording of statuses, exclusion reasons, timing and failures, and the one date
 * convenience check, cannot regress unnoticed. Pure functions, no network, synthetic data only.
 */
import { describe, expect, it } from "vitest";

import type { CampaignLeadResponse } from "@/lib/campaigns/api";
import {
  describeCampaignFailure,
  describeSequenceTiming,
  filterLeadsByStatus,
  formatDate,
  hasUnfinishedLead,
  isDrafting,
  isValidName,
  leadNeedsAttention,
  leadProgressBadgeClass,
  leadProgressLabel,
  REASON_LABELS,
  reasonLabel,
  statusLabel,
  targetDateError,
  todayIso,
} from "@/lib/campaigns/campaigns";

const lead: CampaignLeadResponse = {
  person_id: "p1",
  name: "Jane Doe",
  title: null,
  company_name: null,
  eligibility_result: "eligible",
  exclusion_reason: null,
  sequence_id: null,
  sequence_status: null,
};

describe("labels", () => {
  it("names every exclusion reason the eligibility service can give", () => {
    expect(Object.keys(REASON_LABELS)).toHaveLength(7);
    expect(reasonLabel("opted_out")).toBe("Opted out");
  });

  it("falls back to the raw value for an unknown status or reason", () => {
    expect(statusLabel("awaiting_review")).toBe("Awaiting review");
    expect(statusLabel("brand_new")).toBe("brand_new");
    expect(reasonLabel("brand_new")).toBe("brand_new");
  });
});

describe("leadProgressLabel", () => {
  it("shows the exclusion reason for an excluded lead", () => {
    expect(
      leadProgressLabel({ ...lead, eligibility_result: "excluded", exclusion_reason: "opted_out" }),
    ).toBe("Excluded: Opted out");
  });

  it("shows the sequence state of an eligible lead, or Not started without one", () => {
    expect(leadProgressLabel({ ...lead, sequence_status: "needs_attention" })).toBe(
      "Needs attention",
    );
    expect(leadProgressLabel(lead)).toBe("Not started");
  });

  it("shows Needs attention (orange) for a Ready sequence with a warning, a clean one stays Ready", () => {
    const warned = { ...lead, sequence_status: "ready" as const, warning_count: 1 };
    expect(leadProgressLabel(warned)).toBe("Needs attention");
    expect(leadProgressBadgeClass(warned)).toBe("badge badge-warn");
    const clean = { ...lead, sequence_status: "ready" as const, warning_count: 0 };
    expect(leadProgressLabel(clean)).toBe("Ready");
    expect(leadProgressBadgeClass(clean)).toBe("badge badge-ok");
  });
});

describe("drafting state", () => {
  it("polls only while generating", () => {
    expect(isDrafting("generating")).toBe(true);
    expect(isDrafting("draft")).toBe(false);
    expect(isDrafting(undefined)).toBe(false);
  });

  it("offers a retry only when a lead is still generating", () => {
    expect(hasUnfinishedLead([lead])).toBe(false);
    expect(hasUnfinishedLead([lead, { ...lead, sequence_status: "generating" }])).toBe(true);
  });
});

describe("describeSequenceTiming", () => {
  it("reads the stored follow-up offsets (D-082)", () => {
    expect(
      describeSequenceTiming({ follow_up_1_business_day: 3, follow_up_2_business_day: 7 }),
    ).toBe(
      "First email, follow-up 1 after 3 calendar days, follow-up 2 after 7 calendar days (next Monday if weekend)",
    );
  });

  it("falls back to a generic sentence when the config has no days", () => {
    expect(describeSequenceTiming({})).toBe("Default three-email sequence");
  });
});

describe("dates", () => {
  it("formats timestamps as an IST date and shows a dash for nothing or nonsense", () => {
    expect(formatDate("2026-11-29T23:30:00Z")).toBe("2026-11-30");
    expect(formatDate(null)).toBe("—");
    expect(formatDate("not a date")).toBe("—");
  });

  it("accepts an empty target date, today and the future, and rejects the past", () => {
    const today = todayIso(new Date("2026-11-29T10:00:00Z"));
    expect(today).toBe("2026-11-29");
    expect(targetDateError("", today)).toBeNull();
    expect(targetDateError("2026-11-29", today)).toBeNull();
    expect(targetDateError("2026-12-31", today)).toBeNull();
    expect(targetDateError("2026-11-28", today)).toBe("The target date cannot be in the past.");
  });
});

describe("isValidName", () => {
  it("rejects blank and over-long names and accepts a trimmed one", () => {
    expect(isValidName("   ")).toBe(false);
    expect(isValidName("x".repeat(256))).toBe(false);
    expect(isValidName("  Q1 push ")).toBe(true);
  });
});

describe("describeCampaignFailure", () => {
  it("uses fixed messages by status and the server's fixed detail where it is safe", () => {
    expect(describeCampaignFailure(undefined)).toMatch(/Cannot reach the server/);
    expect(describeCampaignFailure(403)).toMatch(/Not permitted/);
    expect(describeCampaignFailure(404, { detail: "Segment not found" })).toBe("Segment not found");
    expect(describeCampaignFailure(409, { detail: "The campaign was already submitted" })).toBe(
      "The campaign was already submitted",
    );
    expect(describeCampaignFailure(422, { detail: "The campaign has no eligible leads" })).toBe(
      "The campaign has no eligible leads",
    );
  });

  it("never shows a body that is not a plain detail string", () => {
    expect(describeCampaignFailure(422, { detail: [{ msg: "secret" }] })).not.toMatch(/secret/);
    expect(describeCampaignFailure(500, { detail: "stack trace" })).toBe(
      "Something went wrong. Please try again.",
    );
  });
});

describe("lead table highlight and status filter", () => {
  it("flags needs_attention, rejected, and any warning or failure; a clean lead is not flagged", () => {
    expect(leadNeedsAttention({ ...lead, sequence_status: "ready" })).toBe(false);
    expect(leadNeedsAttention({ ...lead, sequence_status: "ready", warning_count: 1 })).toBe(true);
    expect(leadNeedsAttention({ ...lead, sequence_status: "ready", failure_count: 2 })).toBe(true);
    expect(leadNeedsAttention({ ...lead, sequence_status: "needs_attention" })).toBe(true);
    expect(leadNeedsAttention({ ...lead, sequence_status: "rejected" })).toBe(true);
    expect(leadNeedsAttention({ ...lead, sequence_status: "approved" })).toBe(false);
  });

  it("filters by sequence status; All keeps every lead", () => {
    const ready = { ...lead, person_id: "r", sequence_status: "ready" as const };
    const generating = { ...lead, person_id: "g", sequence_status: "generating" as const };
    const stuck = { ...lead, person_id: "s", sequence_status: "needs_attention" as const };
    const all = [ready, generating, stuck, lead];
    expect(filterLeadsByStatus(all, "all")).toHaveLength(4);
    expect(filterLeadsByStatus(all, "ready")).toEqual([ready]);
    expect(filterLeadsByStatus(all, "needs_attention")).toEqual([stuck]);
    expect(filterLeadsByStatus(all, "generating")).toEqual([generating]);
    expect(filterLeadsByStatus(all, "approved")).toEqual([]);
  });
});
