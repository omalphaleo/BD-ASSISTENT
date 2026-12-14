/**
 * Tests for the Opt-outs display helpers (task M3-B1).
 *
 * Needed so the labels, filter choices and date wording cannot change unnoticed. The helpers are
 * pure functions: no network and no server rule is involved.
 */
import { describe, expect, it } from "vitest";

import { formatDate, sourceLabel, STATUS_OPTIONS } from "@/lib/optouts/optouts";

describe("sourceLabel", () => {
  it("names the three known sources", () => {
    expect(sourceLabel("manual")).toBe("Added by hand");
    expect(sourceLabel("imported")).toBe("Imported");
    expect(sourceLabel("reply")).toBe("Reply");
  });

  it("falls back to the raw value for a source this build does not know", () => {
    expect(sourceLabel("webhook")).toBe("webhook");
  });
});

describe("formatDate", () => {
  it("shows the IST calendar date of a timestamp", () => {
    expect(formatDate("2026-11-27T23:30:00Z")).toBe("28 Nov 2026");
  });

  it("shows a dash for a missing or unreadable value", () => {
    expect(formatDate(null)).toBe("—");
    expect(formatDate(undefined)).toBe("—");
    expect(formatDate("not a date")).toBe("—");
  });
});

describe("STATUS_OPTIONS", () => {
  it("offers active first, which is the server's default", () => {
    expect(STATUS_OPTIONS.map((option) => option.value)).toEqual(["active", "removed", "all"]);
  });
});
