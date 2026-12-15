/** Pure tests for the M6-B5 reply-settings warning and failure helpers. */

import { describe, expect, it } from "vitest";

import { replySettingsFailure, thresholdWarning } from "@/lib/admin/reply-settings";

describe("reply settings helpers", () => {
  it("warns only outside the approved confidence band", () => {
    expect(thresholdWarning(0.49)).toContain("low");
    expect(thresholdWarning(0.5)).toBeNull();
    expect(thresholdWarning(0.9)).toBeNull();
    expect(thresholdWarning(0.91)).toContain("high");
  });

  it("maps API failures to stable admin-facing messages", () => {
    expect(replySettingsFailure(403)).toContain("not allowed");
    expect(replySettingsFailure(409)).toContain("changed");
    expect(replySettingsFailure(422)).toContain("invalid");
  });
});
