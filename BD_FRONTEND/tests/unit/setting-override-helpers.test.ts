/**
 * Tests for the cadence preview and the custom-settings helpers (T-358).
 *
 * Needed so the "0,3,7" wording, the status vocabulary, the launch-block rule and the form
 * conversion stay stable. Pure functions only; the server owns the real rules.
 */
import { describe, expect, it } from "vitest";

import {
  describeCadence,
  describeOffsets,
  parseCadence,
} from "@/lib/campaigns/cadence";
import {
  isLaunchBlockedByOverride,
  overrideStatusLabel,
  toCustomSettings,
  toOverrideDraft,
} from "@/lib/campaigns/setting-override";

describe("cadence", () => {
  it("previews 0,3,7 as day 0, +3 (day 3) and +7 (day 10)", () => {
    expect(describeCadence("0,3,7")).toBe(
      "Step 1: Day 0 • Step 2: +3 days (Day 3) • Step 3: +7 days (Day 10)",
    );
  });

  it.each(["1,3,7", "0,-2,5", "0,3", "a,b,c", "", "0,0,7"])(
    "rejects %j",
    (text) => {
      expect(parseCadence(text)).toBeNull();
    },
  );

  it("describes server offsets as a breakdown", () => {
    expect(describeOffsets([0, 3, 10])).toBe(
      "Day 0 → +3d (Day 3) → +7d (Day 10)",
    );
  });
});

describe("override helpers", () => {
  it("blocks launching only while pending or rejected", () => {
    expect(isLaunchBlockedByOverride("pending_approval")).toBe(true);
    expect(isLaunchBlockedByOverride("rejected")).toBe(true);
    expect(isLaunchBlockedByOverride("approved")).toBe(false);
    expect(isLaunchBlockedByOverride(null)).toBe(false);
  });

  it("labels each status", () => {
    expect(overrideStatusLabel(null)).toBe("Default Settings");
    expect(overrideStatusLabel("pending_approval")).toBe(
      "Pending Admin Approval",
    );
    expect(overrideStatusLabel("approved")).toBe("Custom Settings Approved");
    expect(overrideStatusLabel("rejected")).toBe("Override Rejected");
  });

  it("converts typed text to a request and flags a non-number", () => {
    const draft = toOverrideDraft({
      max_per_day: 12,
      max_per_hour: 4,
      max_people_per_company_per_day: 2,
      send_window_start: "09:00",
      send_window_end: "17:00",
      max_emails_per_contact_30d: 3,
      sequence_day_gaps: "0,2,5",
    });
    expect(toCustomSettings(draft)).toEqual({
      settings: {
        max_per_day: 12,
        max_per_hour: 4,
        max_people_per_company_per_day: 2,
        send_window_start: "09:00",
        send_window_end: "17:00",
        max_emails_per_contact_30d: 3,
        sequence_day_gaps: "0,2,5",
      },
    });
    expect(toCustomSettings({ ...draft, max_per_day: "x" })).toHaveProperty(
      "error",
    );
  });
});
