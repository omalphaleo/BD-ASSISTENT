/**
 * Pure tests for the Replies display helpers and address-bar handling (task M6-B6).
 *
 * Needed so category wording, the open/handled/needs-a-label states, the filter round trip through
 * the address bar and the failure texts stay stable. No component, no network; synthetic values.
 */
import { describe, expect, it } from "vitest";

import {
  categoryBadgeClass,
  categoryLabel,
  confidenceLabel,
  describeActionFailure,
  filtersFromParams,
  LABEL_OPTIONS,
  methodLabel,
  queryString,
  replyState,
} from "@/lib/replies/replies";

describe("replies helpers", () => {
  it("labels every category and passes unknown ones through", () => {
    expect(categoryLabel("not_now")).toBe("Not now");
    expect(categoryLabel("from_the_future")).toBe("from_the_future");
  });

  it("offers exactly the six real categories for labeling", () => {
    expect(LABEL_OPTIONS).toHaveLength(6);
    expect(LABEL_OPTIONS).not.toContain("unclear");
    expect(LABEL_OPTIONS).not.toContain("unclassified");
    expect(LABEL_OPTIONS).not.toContain("other");
  });

  it("colours unclear replies as a warning and unknown ones as neutral", () => {
    expect(categoryBadgeClass("unclear")).toContain("badge-warn");
    expect(categoryBadgeClass("mystery")).toBe("badge");
  });

  it("shows confidence as a whole percent and a dash when there is none", () => {
    expect(confidenceLabel(0.824)).toBe("82%");
    expect(confidenceLabel(null)).toBe("—");
    expect(methodLabel("ai")).toBe("AI");
  });

  it("derives the state: handled wins, then needs a label, then not handled", () => {
    expect(replyState({ handled_at: "2031-03-10T04:00:00Z", needs_attention: true }).label).toMatch(
      /^Handled /,
    );
    expect(replyState({ handled_at: null, needs_attention: true }).label).toBe("Needs a label");
    expect(
      replyState({
        handled_at: "2031-03-10T04:00:00Z",
        needs_attention: false,
        auto_opted_out: true,
      }).label,
    ).toBe("Opted out automatically");
    expect(replyState({ handled_at: null, needs_attention: false }).label).toBe("Not handled");
  });

  it("round-trips filters through the address bar and drops unknown values", () => {
    const filters = filtersFromParams({
      campaign: "c1",
      category: "interested",
      status: "open",
      needs_label: "1",
      page: "2",
    });
    expect(filters).toEqual({
      campaign: "c1",
      category: "interested",
      status: "open",
      needsLabel: true,
      page: 2,
    });
    expect(filtersFromParams(Object.fromEntries(new URLSearchParams(queryString(filters))))).toEqual(
      filters,
    );
    expect(filtersFromParams({ category: "bogus", status: "x", page: "-3" })).toEqual({
      campaign: undefined,
      category: undefined,
      status: undefined,
      needsLabel: false,
      page: 0,
    });
    expect(queryString(filtersFromParams({}))).toBe("");
  });

  it("maps action failures to plain messages", () => {
    expect(describeActionFailure(undefined)).toContain("Cannot reach");
    expect(describeActionFailure(404)).toContain("not found");
    expect(describeActionFailure(409, "not_relabelable")).toContain("unclear or unclassified");
    expect(describeActionFailure(422, "invalid_label")).toContain("six real categories");
    expect(describeActionFailure(500)).toContain("Something went wrong");
  });
});
