/**
 * Unit tests for the Leads-page to campaign-wizard hand-off (task M4-B2 follow-up).
 *
 * Needed so a saved selection round-trips, bad or missing stored data is ignored instead of
 * crashing the wizard, and blocked storage never throws. Runs in jsdom with synthetic ids only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HANDOFF_KEY, clearHandoff, readHandoff, saveHandoff } from "@/lib/campaigns/handoff";

describe("campaign hand-off", () => {
  beforeEach(() => window.sessionStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it("round-trips a selection and forgets it when cleared", () => {
    const handoff = { filters: { industries: ["Pharma"] }, personIds: ["a", "b"], count: 2 };
    expect(saveHandoff(handoff)).toBe(true);
    expect(readHandoff()).toEqual(handoff);

    clearHandoff();
    expect(readHandoff()).toBeNull();
  });

  it("keeps null ids for a select-all hand-off", () => {
    saveHandoff({ filters: {}, personIds: null, count: 120 });
    expect(readHandoff()).toEqual({ filters: {}, personIds: null, count: 120 });
  });

  it.each([
    ["not JSON", "{oops"],
    ["a string", JSON.stringify("x")],
    ["ids that are not strings", JSON.stringify({ filters: {}, personIds: [1], count: 1 })],
    ["a missing count", JSON.stringify({ filters: {}, personIds: null })],
  ])("ignores stored data that is %s", (_label, raw) => {
    window.sessionStorage.setItem(HANDOFF_KEY, raw);
    expect(readHandoff()).toBeNull();
  });

  it("does not throw when storage is blocked", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(saveHandoff({ filters: {}, personIds: null, count: 1 })).toBe(false);
    expect(readHandoff()).toBeNull();
  });
});
