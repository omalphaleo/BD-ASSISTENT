/**
 * Unit tests for the admin sending helpers (task M5-A9).
 *
 * Needed so the refusal sentences, the warning texts, the clock-offset wording and the cheap
 * input checks cannot change unnoticed. Pure functions only; no API call is made.
 */
import { describe, expect, it } from "vitest";

import {
  describeAdminFailure,
  describeAdminReadFailure,
  formatClockOffset,
  looksLikeAddress,
  normalizeAddress,
  parseWholeNumber,
  problemOf,
  warningLabel,
} from "@/lib/admin/sending";

describe("problemOf", () => {
  it("reads code, warnings and problems from a server body", () => {
    expect(problemOf({ code: "limit_conflict", warnings: ["a"], problems: ["b"] })).toEqual({
      code: "limit_conflict",
      warnings: ["a"],
      problems: ["b"],
    });
  });

  it("returns empty values for anything that is not a body", () => {
    expect(problemOf(undefined)).toEqual({ code: undefined, warnings: [], problems: [] });
    expect(problemOf("oops").warnings).toEqual([]);
  });
});

describe("describeAdminFailure", () => {
  it("maps a known refusal code to its fixed sentence", () => {
    expect(describeAdminFailure(409, { code: "mailbox_in_use" })).toContain("running or paused");
    expect(describeAdminFailure(409, { code: "real_sending_active" })).toContain("real sending");
  });

  it("explains a missing answer, a forbidden call and an unknown failure", () => {
    expect(describeAdminFailure(undefined, undefined)).toContain("Cannot reach");
    expect(describeAdminFailure(403, undefined)).toContain("not allowed");
    expect(describeAdminFailure(500, undefined)).toContain("Something went wrong");
  });

  it("uses a fixed sentence for reads", () => {
    expect(describeAdminReadFailure(403)).toContain("not allowed");
  });
});

describe("warningLabel", () => {
  it("translates a known code and passes an unknown one through", () => {
    expect(warningLabel("contact_limit_below_sequence_length")).toContain("3-email");
    expect(warningLabel("new_code")).toBe("new_code");
  });
});

describe("formatClockOffset", () => {
  it("writes days, hours and minutes, and 'no shift' for zero", () => {
    expect(formatClockOffset(0)).toBe("no shift");
    expect(formatClockOffset(86400 + 3600 * 2 + 60)).toBe("+1 day 2 hours 1 minute");
    expect(formatClockOffset(5)).toBe("+under a minute");
  });
});

describe("input checks", () => {
  it("parses only whole non-negative numbers", () => {
    expect(parseWholeNumber(" 30 ")).toBe(30);
    expect(parseWholeNumber("1.5")).toBeNull();
    expect(parseWholeNumber("")).toBeNull();
    expect(parseWholeNumber("-1")).toBeNull();
  });

  it("normalises and screens test-recipient addresses, rejecting wildcards and domains", () => {
    expect(normalizeAddress("  Demo@Example.Test ")).toBe("demo@example.test");
    expect(looksLikeAddress("demo@example.test")).toBe(true);
    expect(looksLikeAddress("*@example.test")).toBe(false);
    expect(looksLikeAddress("example.test")).toBe(false);
    expect(looksLikeAddress("a b@example.test")).toBe(false);
  });
});
